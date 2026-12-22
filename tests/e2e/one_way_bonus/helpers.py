"""Shared helpers for the 4-tier One-Way Bonus E2E test suite (`R1-R5`).

Read-only reuse of `tests.e2e.m7_upgrade.harness` and `tests.e2e.prod_improvements.helpers`.
All database operations run exclusively against isolated temporary SQLite databases,
with zero live egress to `elal.com` and zero modification to `data/vacation_planner.db`.
"""
from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import uuid
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import parse_qs, unquote_plus, urlparse

from backend.app.main import VacationPlannerTestClient
from backend.app.storage_cache.repository import SQLiteRepository
from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_DEP_2,
    CLEAN_RET,
    CLEAN_RET_2,
    PESACH_DEP,
    PESACH_RET,
    SHABBAT_FRI,
    SHABBAT_SAT,
    SUKKOT_DEP,
    SUKKOT_RET,
    YK_DAY,
    YK_EVE,
    ChromeCDPSession,
    EnvGuard,
    M7TestEnv,
    alert_cabins,
    alert_min_seats,
    alert_name,
    alert_status,
    click_card_more_item,
    is_matched_status,
    open_desktop_menu,
    open_mobile_more_sheet,
    open_search_filters_drawer,
    toggle_calendar_via_ui,
    toggle_locale_via_ui,
    unwrap_alert,
    unwrap_favorite,
)
from tests.e2e.prod_improvements.helpers import (
    assert_booking_modal_geometry,
    assert_no_admin_leakage,
    cdp_enable_clipboard,
    cdp_enable_touch,
    cdp_hover_selector,
    cdp_move_mouse,
    cdp_press_space,
    cdp_settle_and_assert_clean,
    has_zero_of_100,
    http_get_text,
    open_booking_modal,
    open_favorites_view,
    open_hunter_view,
    run_specific_search_in_browser,
    set_bonus_inventory_timestamps,
    sync_dest_roundtrip,
    wait_spa_boot,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

# ---------------------------------------------------------------------------
# Deterministic Future 2027 Date Constants (verified > 2026-12-02 UTC)
# ---------------------------------------------------------------------------
SUKKOT_INBOUND_DATE = "2027-10-19"        # Tue, Chol HaMoed Sukkot 2027 (Workplace + MoE holiday)
SUKKOT_SEARCH_DEP = "2027-10-14"          # Thu (5 nights before 2027-10-19; non-Shabbat, non-YK)
OCT5_INBOUND_DATE = "2027-10-05"          # Tue, Oct 5 2027 (non-holiday; -3d is RH, +5d is YK Eve)
OCT5_SEARCH_DEP = "2027-09-30"            # Thu (5 nights before 2027-10-05)
PESACH_OUTBOUND_DATE = "2027-04-25"       # Sun, Chol HaMoed Pesach 2027 (Workplace + MoE holiday)
PESACH_INBOUND_DATE = "2027-04-26"        # Mon, Chol HaMoed Pesach 2027 (Workplace + MoE holiday)
PESACH_SEARCH_RET = "2027-04-30"          # Fri morning window end
CLEAN_OUTBOUND_DATE = CLEAN_DEP           # 2027-05-03 (Mon, non-holiday, non-Shabbat, non-YK)
CLEAN_INBOUND_DATE = CLEAN_RET            # 2027-05-10 (Mon, non-holiday, non-Shabbat, non-YK)
SHABBAT_MISSING_INBOUND_DATE = "2027-05-13"   # Thu (-5d = Sat 2027-05-08, -6d = Fri 2027-05-07)
YK_MISSING_OUTBOUND_DATE = "2027-10-06"       # Wed (+5d = Mon 2027-10-11 YK Day)
YK_MISSING_INBOUND_DATE = "2027-10-14"        # Thu (-3d = Mon 2027-10-11 YK Day, -4d = Sun YK Eve)
PAST_ONE_WAY_DATE = "2026-06-15"              # Mon, strictly < 2026-12-02 for DATE_PASSED / 422 tests
WINTER_SKI_DATE = "2027-01-11"                # Mon, Jan 2027 winter date for SNOW_AND_SKI tests

# ---------------------------------------------------------------------------
# R5 Static Invariant Constants
# ---------------------------------------------------------------------------
DATA_DB_EXPECTED_SHA256 = "7ab3b5022820df872453b562db6214493d2b61c68d8f1c4e2d16a0005b85f00b"
ARCH_PDF_EXPECTED_SHA256 = "d09734beb214564130bbdee7f05d5b079c22ba0cf5fe15aadc17653394e26c9d"
EXPECTED_APP_CSS_MIN_WIDTHS = [560, 640, 768, 900, 1024, 1180, 1260, 1280, 1360, 1440]
EXPECTED_SW_CACHE_NAME = "family-vacation-planner-v40"
FORBIDDEN_CLIENT_FILES = (
    "frontend/index.html",
    "frontend/src/app.js",
    "frontend/src/m6_features.js",
    "frontend/src/styles/app.css",
    "frontend/src/styles/m6_features.css",
    "frontend/public/manifest.webmanifest",
    "frontend/src/types/domain.ts",
)

# Viewport presets: (width, height, mobile, dpr)
VIEWPORT_DESKTOP = (1440, 900, False, 1)
VIEWPORT_TABLET = (768, 1024, True, 2)
VIEWPORT_MOBILE_390 = (390, 844, True, 2)
VIEWPORT_MOBILE_360 = (360, 800, True, 2)

# All 8 high-resolution preview screenshot stems emitted by Tier 4 when FVP_ONEWAY_SCREENSHOT_DIR is set
ONEWAY_SCREENSHOT_STEMS = (
    "01_desktop_rtl_oneway_cards",
    "02_desktop_ltr_oneway_cards",
    "03_mobile_390_rtl_oneway_cards",
    "04_mobile_360_rtl_oneway_cards",
    "05_mobile_390_ltr_oneway_cards",
    "06_desktop_rtl_alert_modal",
    "07_mobile_390_rtl_alert_modal",
    "08_desktop_rtl_guest_auth_gate",
)

_HEBREW_RE = re.compile(r"[\u0590-\u05FF]")
_EXTERNAL_BLOCKED_URLS = [
    "*fonts.googleapis.com*",
    "*fonts.gstatic.com*",
    "*elal.com*",
    "*google.com*",
    "*accounts.google.com*",
    "*googleapis.com*",
]

_ACTIVE_OW_BROWSERS: list["OneWayCDPSession"] = []


@atexit.register
def _cleanup_any_stray_ow_browsers() -> None:
    """Failsafe process cleanup so interrupted runs never leak headless Chrome processes."""
    for br in list(_ACTIVE_OW_BROWSERS):
        try:
            br.close()
        except Exception:
            pass
    _ACTIVE_OW_BROWSERS.clear()


# ---------------------------------------------------------------------------
# Hardened Chrome CDP Session Subclasses (Read-Only over harness.py)
# ---------------------------------------------------------------------------
class OneWayCDPSession(ChromeCDPSession):
    """ChromeCDPSession with external-egress blocking, network tracking, and FVP_ONEWAY_SCREENSHOT_DIR capture."""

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
        _ACTIVE_OW_BROWSERS.append(self)
        self.call("Network.setBlockedURLs", {"urls": _EXTERNAL_BLOCKED_URLS})

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self in _ACTIVE_OW_BROWSERS:
                _ACTIVE_OW_BROWSERS.remove(self)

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
        """Reset cookies, storage, viewport, touch emulation, JS errors, and network log."""
        self.clear_cookies()
        self.external_requests.clear()
        self.set_viewport(width, height, mobile=mobile, dpr=dpr)
        cdp_enable_touch(self, enabled=mobile)
        try:
            cdp_move_mouse(self, 4, 4, after_ms=40)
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

    def capture_oneway_screenshot(self, stem: str, *, full_page: bool = False) -> Optional[Path]:
        """Capture a validated PNG preview when `FVP_ONEWAY_SCREENSHOT_DIR` is set."""
        out_dir_raw = os.environ.get("FVP_ONEWAY_SCREENSHOT_DIR", "").strip()
        if not out_dir_raw:
            return None
        out_dir = Path(out_dir_raw)
        out_dir.mkdir(parents=True, exist_ok=True)
        params: dict[str, Any] = {"format": "png", "fromSurface": True}
        restore_metrics: Optional[dict[str, Any]] = None
        if full_page:
            try:
                cdp_move_mouse(self, 2, 2, after_ms=60)
            except Exception:
                pass
            metrics = self.eval(
                """
                (() => {
                  if (document.activeElement && typeof document.activeElement.blur === 'function') {
                    document.activeElement.blur();
                  }
                  window.scrollTo(0, 0);
                  return {
                    w: Math.round(window.innerWidth),
                    h: Math.round(window.innerHeight),
                    dpr: Number(window.devicePixelRatio || 1),
                    mobile: Boolean(window.matchMedia('(pointer: coarse)').matches || window.innerWidth <= 900),
                    docH: Math.ceil(Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)),
                  };
                })()
                """
            )
            self.pump(120)
            if isinstance(metrics, dict) and int(metrics.get("docH") or 0) > int(metrics.get("h") or 0):
                restore_metrics = {
                    "width": int(metrics["w"]),
                    "height": int(metrics["h"]),
                    "deviceScaleFactor": float(metrics["dpr"]),
                    "mobile": bool(metrics["mobile"]),
                }
                self.call(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        **restore_metrics,
                        "height": int(metrics["docH"]),
                    },
                )
                self.pump(150)
            else:
                params["captureBeyondViewport"] = True
        try:
            res = self.call("Page.captureScreenshot", params)
        finally:
            if restore_metrics is not None:
                self.call("Emulation.setDeviceMetricsOverride", restore_metrics)
                self.pump(80)
        b64 = str((res.get("result") or {}).get("data") or "")
        assert b64, f"Empty screenshot payload for {stem}"
        png_bytes = base64.b64decode(b64)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n"), f"Invalid PNG header for {stem}"
        assert len(png_bytes) > 5000, f"Screenshot {stem} suspiciously small ({len(png_bytes)} bytes)"
        out_path = out_dir / f"{stem}.png"
        out_path.write_bytes(png_bytes)
        return out_path


class OneWayDesktopCDPSession(OneWayCDPSession):
    """Desktop Chrome session answering `(hover: hover) and (pointer: fine)` for authentic desktop cards."""

    EXTRA_CHROME_ARGS = ChromeCDPSession.HOVER_DESKTOP_CHROME_ARGS


def capture_oneway_screenshot(
    browser: OneWayCDPSession,
    stem: str,
    *,
    full_page: bool = False,
) -> Optional[Path]:
    """Module-level convenience wrapper around `OneWayCDPSession.capture_oneway_screenshot`."""
    return browser.capture_oneway_screenshot(stem, full_page=full_page)


# ---------------------------------------------------------------------------
# Date Utility Helpers
# ---------------------------------------------------------------------------
def shift_iso_date(iso_str: str, delta_days: int) -> str:
    return (date.fromisoformat(iso_str) + timedelta(days=delta_days)).isoformat()


def near_today_weekday_iso(min_days_ahead: int = 3) -> str:
    """Return a future weekday (Sun-Thu, avoiding Fri/Sat Shabbat) ~3-4 days from UTC today."""
    today = datetime.now(UTC).date()
    for offset in range(min_days_ahead, min_days_ahead + 6):
        cand = today + timedelta(days=offset)
        # Python weekday(): Mon=0..Thu=3, Fri=4, Sat=5, Sun=6
        if cand.weekday() not in (4, 5):
            return cand.isoformat()
    return (today + timedelta(days=min_days_ahead)).isoformat()


# ---------------------------------------------------------------------------
# Deterministic One-Way & Mixed Inventory Seeding Helpers
# ---------------------------------------------------------------------------
_EXTRA_FLIGHT_DEFAULTS: dict[str, dict[str, tuple[str, str, str]]] = {
    "DXB": {"OUTBOUND": ("LY971", "09:15", "14:25"), "INBOUND": ("LY972", "16:10", "17:45")},
    "WAW": {"OUTBOUND": ("LY563", "07:05", "10:15"), "INBOUND": ("LY564", "11:45", "16:35")},
    "SZG": {"OUTBOUND": ("LY5113", "07:45", "10:35"), "INBOUND": ("LY5114", "12:00", "16:30")},
    "LCA": {"OUTBOUND": ("LY2431", "08:20", "09:20"), "INBOUND": ("LY2432", "10:40", "11:40")},
}


def sync_one_way_leg(
    env: M7TestEnv,
    dest: str,
    flight_date: str,
    direction: Literal["OUTBOUND", "INBOUND"],
    *,
    flight_number: Optional[str] = None,
    economy_seats: int | str = "2+",
    premium_seats: int | str = 0,
    business_seats: int | str = 0,
    dep_time: Optional[str] = None,
    arr_time: Optional[str] = None,
    client: Optional[VacationPlannerTestClient] = None,
) -> dict[str, Any]:
    """Sync a single OUTBOUND or INBOUND El Al bonus leg into isolated `env.db_path`."""
    dest_u = dest.upper()
    dir_u = direction.upper()
    if flight_number is None and dest_u in _EXTRA_FLIGHT_DEFAULTS:
        d_fn, d_dep, d_arr = _EXTRA_FLIGHT_DEFAULTS[dest_u][dir_u]
        flight_number = d_fn
        dep_time = dep_time or d_dep
        arr_time = arr_time or d_arr
    row = env.flight_row(
        dest_u,
        flight_date,
        dir_u,
        flight_number=flight_number,
        economy_seats=economy_seats,
        premium_seats=premium_seats,
        business_seats=business_seats,
        dep_time=dep_time,
        arr_time=arr_time,
    )
    start_d = shift_iso_date(flight_date, -2)
    end_d = shift_iso_date(flight_date, 2)
    resp = env.sync_flights(
        [row],
        destinations=[dest_u],
        start_date=start_d,
        end_date=end_d,
        client=client,
    )
    assert resp.status_code == 200, f"sync_one_way_leg({dest_u}, {flight_date}, {dir_u}) failed: {resp.status_code} {resp.text}"
    return resp.json()


def sync_bkk_inbound_only(
    env: M7TestEnv,
    *,
    flight_date: str = SUKKOT_INBOUND_DATE,
    flight_number: str = "LY084",
    dep_time: str = "16:05",
    arr_time: str = "22:55",
    economy_seats: int | str = "2+",
    premium_seats: int | str = 0,
    business_seats: int | str = 0,
    client: Optional[VacationPlannerTestClient] = None,
) -> dict[str, Any]:
    """Seed canonical Bangkok INBOUND_ONLY bonus flight (default: LY084 on Sukkot 2027-10-19)."""
    return sync_one_way_leg(
        env,
        "BKK",
        flight_date,
        "INBOUND",
        flight_number=flight_number,
        dep_time=dep_time,
        arr_time=arr_time,
        economy_seats=economy_seats,
        premium_seats=premium_seats,
        business_seats=business_seats,
        client=client,
    )


def sync_fco_outbound_only(
    env: M7TestEnv,
    *,
    flight_date: str = PESACH_OUTBOUND_DATE,
    flight_number: str = "LY385",
    dep_time: str = "07:15",
    arr_time: str = "10:00",
    economy_seats: int | str = "2+",
    premium_seats: int | str = 0,
    business_seats: int | str = 0,
    client: Optional[VacationPlannerTestClient] = None,
) -> dict[str, Any]:
    """Seed canonical Rome OUTBOUND_ONLY bonus flight (default: LY385 on Pesach 2027-04-25)."""
    return sync_one_way_leg(
        env,
        "FCO",
        flight_date,
        "OUTBOUND",
        flight_number=flight_number,
        dep_time=dep_time,
        arr_time=arr_time,
        economy_seats=economy_seats,
        premium_seats=premium_seats,
        business_seats=business_seats,
        client=client,
    )


def sync_roundtrip_reference(
    env: M7TestEnv,
    dest: str = "ATH",
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    *,
    out_econ: int | str = "2+",
    in_econ: int | str = "2+",
    client: Optional[VacationPlannerTestClient] = None,
) -> dict[str, Any]:
    """Seed a clean BOTH_DIRECTIONS round-trip reference card alongside one-way cards."""
    resp = env.sync_roundtrip(
        dest=dest,
        dep_date=dep_date,
        ret_date=ret_date,
        out_econ=out_econ,
        in_econ=in_econ,
        reconcile_first=False,
        client=client,
    )
    assert resp.status_code == 200, f"sync_roundtrip_reference({dest}) failed: {resp.status_code} {resp.text}"
    return resp.json()


def sync_paired_and_unpaired_legs(
    env: M7TestEnv,
    dest: str = "FCO",
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    extra_out_date: str = "2027-05-04",
    *,
    client: Optional[VacationPlannerTestClient] = None,
) -> dict[str, Any]:
    """Seed a paired round-trip (dep_date + ret_date) PLUS an unpaired OUTBOUND leg on extra_out_date."""
    dest_u = dest.upper()
    flights = [
        env.flight_row(dest_u, dep_date, "OUTBOUND", flight_number="LY381", economy_seats="2+"),
        env.flight_row(dest_u, ret_date, "INBOUND", flight_number="LY384", economy_seats="2+"),
        env.flight_row(dest_u, extra_out_date, "OUTBOUND", flight_number="LY385", dep_time="15:10", arr_time="18:05", economy_seats="2+"),
    ]
    start_d = min(dep_date, extra_out_date)
    end_d = max(ret_date, extra_out_date)
    resp = env.sync_flights(
        flights,
        destinations=[dest_u],
        start_date=shift_iso_date(start_d, -1),
        end_date=shift_iso_date(end_d, 1),
        client=client,
    )
    assert resp.status_code == 200, f"sync_paired_and_unpaired_legs failed: {resp.status_code} {resp.text}"
    return resp.json()


def clear_env_bonus_rows(env: M7TestEnv) -> int:
    """Ensure isolated temp SQLite schema is initialized, then clear all bonus & proposal rows."""
    if not env._clients:
        env.make_guest_client()
    return env.clear_all_bonus_rows()


def seed_mixed_oneway_and_rt_stream(
    env: M7TestEnv,
    *,
    dep_date: str = SUKKOT_SEARCH_DEP,
    ret_date: str = SUKKOT_INBOUND_DATE,
    client: Optional[VacationPlannerTestClient] = None,
) -> None:
    """Seed canonical 3-card mixed stream (ATH RT + BKK INBOUND_ONLY LY084 + FCO OUTBOUND_ONLY LY385).

    Defaults to 2027-10-14..2027-10-19 so Bangkok LY084 carries genuine Chol HaMoed Sukkot holiday context.
    """
    clear_env_bonus_rows(env)
    if date.fromisoformat(ret_date).weekday() == 4:
        # El Al Shabbat rules require Friday departures & arrivals strictly before 14:00.
        ath_resp = env.sync_flights(
            [
                env.flight_row("ATH", dep_date, "OUTBOUND", economy_seats="2+"),
                env.flight_row("ATH", ret_date, "INBOUND", dep_time="08:30", arr_time="10:35", economy_seats="2+"),
            ],
            destinations=["ATH"],
            start_date=dep_date,
            end_date=ret_date,
            client=client,
        )
        assert ath_resp.status_code == 200, f"ATH Friday-morning RT sync failed: {ath_resp.status_code} {ath_resp.text}"
        sync_bkk_inbound_only(
            env, flight_date=ret_date, flight_number="LY084", dep_time="06:15", arr_time="13:05", economy_seats="2+", client=client
        )
    else:
        sync_roundtrip_reference(env, dest="ATH", dep_date=dep_date, ret_date=ret_date, out_econ="2+", in_econ="2+", client=client)
        sync_bkk_inbound_only(env, flight_date=ret_date, flight_number="LY084", economy_seats="2+", client=client)
    sync_fco_outbound_only(env, flight_date=dep_date, flight_number="LY385", economy_seats="2+", client=client)
    set_bonus_inventory_timestamps(env.db_path, age_hours=1.5)


def seed_uncatalogued_one_way(
    db_path: Path,
    dest: str = "ZZZ",
    flight_date: str = CLEAN_OUTBOUND_DATE,
    direction: Literal["OUTBOUND", "INBOUND"] = "OUTBOUND",
    *,
    economy_seats: int = 2,
    economy_points: int = 15000,
    age_hours: float = 1.0,
    expires_in_hours: float = 168.0,
) -> None:
    """Directly INSERT an uncatalogued destination (e.g. 'ZZZ') one-way leg into isolated `elal_bonus_availability`."""
    dest_u = dest.upper()
    dir_u = direction.upper()
    now = datetime.now(UTC).replace(microsecond=0)
    f_iso = (now - timedelta(hours=age_hours)).isoformat().replace("+00:00", "Z")
    e_iso = (now + timedelta(hours=expires_in_hours)).isoformat().replace("+00:00", "Z")
    two_plus = 1 if economy_seats >= 2 else 0
    origin_iata = "TLV" if dir_u == "OUTBOUND" else dest_u
    target_iata = dest_u if dir_u == "OUTBOUND" else "TLV"
    flt_num = "LY991" if dir_u == "OUTBOUND" else "LY992"
    dep_t, arr_t = ("08:00", "11:00") if dir_u == "OUTBOUND" else ("14:00", "17:00")
    row = (
        f"{flt_num}_{dest_u}_{flight_date}",
        origin_iata,
        target_iata,
        dir_u,
        flt_num,
        "LY",
        flight_date,
        dep_t,
        arr_t,
        int(economy_seats),
        two_plus,
        "E",
        0,
        0,
        "P",
        0,
        0,
        "I",
        "ZONE_B",
        int(economy_points),
        int(economy_points * 2),
        int(economy_points * 3),
        0,
        45.0,
        "https://www.elal.com/rbddataclients/#live",
        f_iso,
        e_iso,
    )
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO elal_bonus_availability (
                id, origin_iata, destination_iata, direction, flight_number, operating_carrier,
                flight_date, departure_time_local, arrival_time_local,
                economy_award_seats, economy_seats_is_two_plus, economy_rbd_code,
                premium_award_seats, premium_seats_is_two_plus, premium_rbd_code,
                business_award_seats, business_seats_is_two_plus, business_rbd_code,
                award_zone, economy_points_per_pax, premium_points_per_pax, business_points_per_pax,
                flycard_promo_active, taxes_usd_per_pax, source_url, fetched_at, expires_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            row,
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Pre-Migration Legacy SQLite DB Builder (Exact 17-table Pre-M1 Schema)
# ---------------------------------------------------------------------------
_LEGACY_FLIGHT_ITINERARIES_DDL = """
CREATE TABLE IF NOT EXISTS flight_itineraries (
    id TEXT PRIMARY KEY,
    search_query_id TEXT NOT NULL REFERENCES flight_search_queries(id) ON DELETE CASCADE,
    origin_iata TEXT NOT NULL,
    destination_iata TEXT NOT NULL,
    return_origin_iata TEXT NOT NULL,
    destination_city_he TEXT NOT NULL,
    destination_city_en TEXT NOT NULL,
    departure_date TEXT NOT NULL,
    return_date TEXT NOT NULL,
    trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),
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
""".strip()

_LEGACY_SAVED_PROPOSALS_DDL = """
CREATE TABLE IF NOT EXISTS saved_proposals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proposal_fingerprint TEXT NOT NULL,
    source_proposal_id TEXT,
    origin_iata TEXT NOT NULL DEFAULT 'TLV',
    destination_iata TEXT NOT NULL,
    destination_city_he TEXT NOT NULL,
    destination_city_en TEXT NOT NULL,
    departure_date TEXT NOT NULL,
    return_date TEXT NOT NULL,
    trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),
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
""".strip()

_LEGACY_SAVED_ALERTS_DDL = """
CREATE TABLE IF NOT EXISTS saved_alerts (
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
        'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY'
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
    live_matches_count INTEGER NOT NULL DEFAULT 0,
    last_matched_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
""".strip()


def _replace_table_ddl(schema_sql: str, table_name: str, legacy_ddl: str) -> str:
    pattern = re.compile(
        rf"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+{re.escape(table_name)}\s*\(.*?\);",
        re.DOTALL | re.IGNORECASE,
    )
    replaced, count = pattern.subn(legacy_ddl, schema_sql, count=1)
    assert count == 1, f"Failed to locate CREATE TABLE {table_name} in schema.sql"
    return replaced


def build_legacy_pre_migration_db(db_path: Path) -> dict[str, str]:
    """Create a pre-M1 17-table SQLite DB with legacy NOT NULL & 3-value match_direction CHECK constraints.

    Populates 1 legacy user, 1 legacy round-trip `saved_proposals` row, and 1 legacy `OUTBOUND_ONLY` `saved_alerts` row
    so opening `VacationPlannerTestClient(db_path=db_path)` exercises full idempotent migration.
    """
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    base_sql = (REPO_ROOT / "backend/app/db/schema.sql").read_text(encoding="utf-8")
    legacy_sql = _replace_table_ddl(base_sql, "flight_itineraries", _LEGACY_FLIGHT_ITINERARIES_DDL)
    legacy_sql = _replace_table_ddl(legacy_sql, "saved_proposals", _LEGACY_SAVED_PROPOSALS_DDL)
    legacy_sql = _replace_table_ddl(legacy_sql, "saved_alerts", _LEGACY_SAVED_ALERTS_DDL)

    user_id = str(uuid.uuid4())
    fav_id = str(uuid.uuid4())
    alert_id = str(uuid.uuid4())
    email = "legacy.migration@gmail.com"
    google_sub = f"google-sub-{hashlib.sha256(email.encode('utf-8')).hexdigest()[:24]}"
    unsub_sha = hashlib.sha256(f"legacy-unsub-{alert_id}".encode("utf-8")).hexdigest()

    legacy_snapshot = {
        "proposal_id": f"legacy-{fav_id[:8]}",
        "combined_trip_optimization_score": 82.5,
        "workplace_vacation_days_cost": 4.0,
        "itinerary": {
            "origin_iata": "TLV",
            "destination_iata": "FCO",
            "return_origin_iata": "FCO",
            "destination_city_he": "רומא",
            "destination_city_en": "Rome",
            "departure_date": CLEAN_DEP,
            "return_date": CLEAN_RET,
            "trip_nights": 7,
            "primary_cabin": "ECONOMY",
            "bonus_direction_coverage": "BOTH_DIRECTIONS",
            "outbound_legs": [{"flight_number": "LY381", "origin_iata": "TLV", "destination_iata": "FCO"}],
            "inbound_legs": [{"flight_number": "LY384", "origin_iata": "FCO", "destination_iata": "TLV"}],
            "min_points_per_bonus_ticket": 15000,
        },
    }

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(legacy_sql)
        conn.execute(
            """
            INSERT INTO users (id, google_sub, email, email_verified, display_name, notification_email, notifications_enabled)
            VALUES (?, ?, ?, 1, 'Legacy User', ?, 1)
            """,
            (user_id, google_sub, email, email),
        )
        conn.execute(
            """
            INSERT INTO saved_proposals (
                id, user_id, proposal_fingerprint, origin_iata, destination_iata,
                destination_city_he, destination_city_en, departure_date, return_date,
                trip_nights, outbound_flight_number, inbound_flight_number,
                primary_cabin, bonus_direction_coverage, seated_passengers_count,
                min_points_per_ticket, total_matmid_points, workdays_off_required,
                combined_trip_optimization_score, user_note, proposal_snapshot_json,
                live_availability_status, return_origin_iata
            ) VALUES (?, ?, ?, 'TLV', 'FCO', 'רומא', 'Rome', ?, ?, 7, 'LY381', 'LY384',
                      'ECONOMY', 'BOTH_DIRECTIONS', 2, 15000, 60000, 4.0, 82.5, 'legacy row', ?, 'AVAILABLE', 'FCO')
            """,
            (
                fav_id,
                user_id,
                hashlib.sha256(f"legacy-fp-{fav_id}".encode("utf-8")).hexdigest(),
                CLEAN_DEP,
                CLEAN_RET,
                json.dumps(legacy_snapshot, ensure_ascii=False),
            ),
        )
        conn.execute(
            """
            INSERT INTO saved_alerts (
                id, user_id, alert_name, origin_iata, destination_iatas_json,
                expanded_airport_iatas_json, date_selection_mode,
                window_start_date, window_end_date, min_trip_nights, max_trip_nights,
                required_seats, match_direction, preferred_cabins_json,
                unsubscribe_token_sha256, notify_email
            ) VALUES (?, ?, 'Legacy Rome Outbound', 'TLV', '["FCO"]', '["FCO"]', 'SPECIFIC_DATES',
                      ?, ?, 4, 10, 2, 'OUTBOUND_ONLY', '["ECONOMY"]', ?, 1)
            """,
            (alert_id, user_id, CLEAN_DEP, CLEAN_RET, unsub_sha),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "user_id": user_id,
        "google_sub": google_sub,
        "email": email,
        "favorite_id": fav_id,
        "alert_id": alert_id,
    }


# ---------------------------------------------------------------------------
# Dedicated One-Way Share Payload Builder (NEVER use M7TestEnv.make_share_plan_payload)
# ---------------------------------------------------------------------------
def make_one_way_share_payload(
    proposal: dict[str, Any],
    *,
    recipients: Optional[list[str]] = None,
    locale: str = "he",
    personal_note: str = "בדיקת שיתוף כרטיס בונוס חד-כיווני",
) -> dict[str, Any]:
    """Build an honest `POST /api/v1/share/email` request body from a one-way proposal."""
    itin = proposal.get("itinerary") or {}
    cov = str(itin.get("bonus_direction_coverage") or "").upper()
    is_inbound = cov == "INBOUND_ONLY"
    dest_iata = str(itin.get("destination_iata") or "BKK").upper()
    dest_name = (
        str(itin.get("destination_city_he") or dest_iata)
        if locale == "he"
        else str(itin.get("destination_city_en") or dest_iata)
    )
    out_legs = itin.get("outbound_legs") or []
    in_legs = itin.get("inbound_legs") or []
    out_leg_txt = ""
    if out_legs:
        lg = out_legs[0]
        out_leg_txt = f"{lg.get('flight_number', '')} ({lg.get('departure_time_local', '')}-{lg.get('arrival_time_local', '')})".strip()
    in_leg_txt = ""
    if in_legs:
        lg = in_legs[0]
        in_leg_txt = f"{lg.get('flight_number', '')} ({lg.get('departure_time_local', '')}-{lg.get('arrival_time_local', '')})".strip()

    pts = itin.get("min_points_one_way") or itin.get("min_points_per_bonus_ticket")
    pts_text = f"{int(pts):,} נק׳ (כיוון אחד)" if (pts and locale == "he") else (f"{int(pts):,} pts (one-way)" if pts else "")

    plan: dict[str, Any] = {
        "destination_name": dest_name,
        "origin_iata": str(itin.get("origin_iata") or "TLV").upper(),
        "destination_iata": dest_iata,
        "departure_date": None if is_inbound else itin.get("departure_date"),
        "return_date": itin.get("return_date") if is_inbound else None,
        "trip_nights": None,
        "is_one_way": True,
        "bonus_direction_coverage": cov,
        "flight_date": proposal.get("flight_date") or itin.get("flight_date"),
        "flight_date_holiday_he": proposal.get("flight_date_holiday_he"),
        "flight_date_holiday_en": proposal.get("flight_date_holiday_en"),
        "outbound_flight": "" if is_inbound else out_leg_txt,
        "return_flight": in_leg_txt if is_inbound else "",
        "bonus_summary": (
            f"בונוס בכיוון חזור בלבד ({in_leg_txt})" if (is_inbound and locale == "he")
            else f"בונוס בכיוון הלוך בלבד ({out_leg_txt})" if locale == "he"
            else f"Return bonus only ({in_leg_txt})" if is_inbound
            else f"Outbound bonus only ({out_leg_txt})"
        ),
        "min_points_text": pts_text,
        "booking_url": str(itin.get("elal_google_flights_url") or ""),
    }
    body: dict[str, Any] = {
        "locale": locale,
        "personal_note": personal_note,
        "plan": plan,
    }
    if recipients is not None:
        body["recipients"] = recipients
    return body


# ---------------------------------------------------------------------------
# Proposal Extraction & Contract #1 Assertion Helpers
# ---------------------------------------------------------------------------
def find_proposals(
    search_json: dict[str, Any],
    *,
    dest_iata: Optional[str] = None,
    coverage: Optional[str] = None,
    flight_number: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Filter `POST /api/v1/vacations/search` proposals by destination, coverage, or flight number."""
    out: list[dict[str, Any]] = []
    for p in search_json.get("proposals") or []:
        itin = p.get("itinerary") or {}
        if dest_iata and str(itin.get("destination_iata") or "").upper() != dest_iata.upper():
            continue
        if coverage and str(itin.get("bonus_direction_coverage") or "").upper() != coverage.upper():
            continue
        if flight_number:
            legs = list(itin.get("outbound_legs") or []) + list(itin.get("inbound_legs") or [])
            nums = {str(lg.get("flight_number") or "").upper() for lg in legs}
            if flight_number.upper() not in nums:
                continue
        out.append(p)
    return out


# ---------------------------------------------------------------------------
# Single-Call API List Helpers & Alert Destination Matching
# ---------------------------------------------------------------------------
def get_alerts(client: VacationPlannerTestClient) -> list[dict[str, Any]]:
    """Fetch user's saved alerts in a single GET request."""
    resp = client.get("/api/v1/alerts")
    assert resp.status_code == 200, f"GET /api/v1/alerts failed: {resp.status_code} {resp.text}"
    body = resp.json()
    alerts = body.get("alerts")
    if alerts is None:
        alerts = body.get("items")
    return list(alerts or [])


def get_favorites(client: VacationPlannerTestClient) -> list[dict[str, Any]]:
    """Fetch user's saved favorites in a single GET request."""
    resp = client.get("/api/v1/favorites")
    assert resp.status_code == 200, f"GET /api/v1/favorites failed: {resp.status_code} {resp.text}"
    body = resp.json()
    items = body.get("items")
    if items is None:
        items = body.get("favorites")
    return list(items or [])


def alert_matches_dest(alert: dict[str, Any], dest_iata: str) -> bool:
    """Return True if dest_iata appears in alert's destination_iatas or expanded_airport_iatas."""
    target = dest_iata.upper()
    iatas = [str(x).upper() for x in (alert.get("destination_iatas") or [])]
    expanded = [str(x).upper() for x in (alert.get("expanded_airport_iatas") or [])]
    return target in iatas or target in expanded


def _is_real_number(val: Any) -> bool:
    """Return True iff val is an int or float (explicitly excluding bool)."""
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_real_int(val: Any) -> bool:
    """Return True iff val is an int (explicitly excluding bool)."""
    return isinstance(val, int) and not isinstance(val, bool)


_ALLOWED_ONE_WAY_CTOS_MODES = frozenset(
    {
        "ONE_WAY_NO_CLIMATE_DATA",
        "ONE_WAY_WITH_CLIMATE",
        "ONE_WAY_STYLE_FILTERED",
    }
)


def assert_honest_one_way_proposal(
    proposal: dict[str, Any],
    expected_dir: Literal["OUTBOUND", "INBOUND"],
    expected_date: str,
    *,
    context: str = "",
) -> None:
    """Strictly enforce PROJECT.md Interface Contract #1 on a one-way bonus proposal."""
    prefix = f"[{context}] " if context else ""
    dir_u = expected_dir.upper()
    expected_cov = "OUTBOUND_ONLY" if dir_u == "OUTBOUND" else "INBOUND_ONLY"

    raw_blob = json.dumps(proposal, ensure_ascii=False)
    assert "LY_CASH" not in raw_blob, f"{prefix}Fabricated LY_CASH leaked into one-way proposal: {raw_blob[:400]}"
    assert "טיסה רגילה" not in raw_blob, f"{prefix}Fabricated 'טיסה רגילה' leaked into one-way proposal"
    assert "regular flight" not in raw_blob.lower(), f"{prefix}Fabricated 'Regular flight' leaked into one-way proposal"

    # Top-level proposal fields
    assert proposal.get("is_one_way") is True, f"{prefix}Expected is_one_way=True, got {proposal.get('is_one_way')!r}"
    assert proposal.get("one_way_direction") == dir_u, (
        f"{prefix}Expected one_way_direction={dir_u!r}, got {proposal.get('one_way_direction')!r}"
    )
    assert proposal.get("flight_date") == expected_date, (
        f"{prefix}Expected flight_date={expected_date!r}, got {proposal.get('flight_date')!r}"
    )
    assert proposal.get("is_merged_multi_holiday") is False, f"{prefix}is_merged_multi_holiday must be False"
    for null_field in (
        "trip_calendar_days",
        "workplace_vacation_days_cost",
        "regular_workdays_count",
        "chol_hamoed_workdays_count",
        "official_holiday_workdays_saved_count",
        "weekend_days_count",
        "holiday_or_weekend_days_count",
        "workdays_saved_count",
        "workday_efficiency_ratio",
        "workday_efficiency_score",
    ):
        assert proposal.get(null_field) is None, (
            f"{prefix}Expected {null_field} is None for one-way proposal, got {proposal.get(null_field)!r}"
        )

    assert proposal.get("is_zero_workday_trip") is False, f"{prefix}is_zero_workday_trip must be False"
    assert proposal.get("per_child_impact") == [], f"{prefix}per_child_impact must be []"
    tot_school = proposal.get("total_school_days_missed_across_children")
    max_school = proposal.get("max_single_child_school_days_missed")
    assert _is_real_int(tot_school) and tot_school == 0, (
        f"{prefix}total_school_days_missed_across_children must be int 0, got {tot_school!r}"
    )
    assert _is_real_int(max_school) and max_school == 0, (
        f"{prefix}max_single_child_school_days_missed must be int 0, got {max_school!r}"
    )
    has_score = proposal.get("holiday_alignment_score")
    assert _is_real_number(has_score) and float(has_score) == 0.0, (
        f"{prefix}holiday_alignment_score must be numeric 0.0, got {has_score!r}"
    )

    ctos = proposal.get("combined_trip_optimization_score")
    assert _is_real_number(ctos) and 0.0 <= float(ctos) <= 100.0, (
        f"{prefix}Expected numeric combined_trip_optimization_score in [0, 100], got {ctos!r}"
    )
    fbvs = proposal.get("flight_bonus_value_score")
    if fbvs is not None:
        assert _is_real_number(fbvs) and 0.0 <= float(fbvs) <= 100.0, (
            f"{prefix}Expected numeric flight_bonus_value_score, got {fbvs!r}"
        )
    bd = proposal.get("ctos_breakdown")
    assert isinstance(bd, dict), f"{prefix}Expected dict ctos_breakdown, got {bd!r}"
    mode = bd.get("mode")
    assert mode in _ALLOWED_ONE_WAY_CTOS_MODES, (
        f"{prefix}Expected ctos_breakdown.mode in {sorted(_ALLOWED_ONE_WAY_CTOS_MODES)}, got {mode!r}"
    )
    if float(bd.get("weather_penalty") or 0.0) <= 0.0:
        assert float(ctos) > 0.0, (
            f"{prefix}Expected combined_trip_optimization_score > 0 when weather_penalty <= 0, got {ctos!r}"
        )
    cal_w = bd.get("calendar_weight")
    cal_c = bd.get("calendar_contribution")
    assert _is_real_number(cal_w) and float(cal_w) == 0.0, f"{prefix}calendar_weight must be numeric 0.0, got {cal_w!r}"
    assert _is_real_number(cal_c) and float(cal_c) == 0.0, (
        f"{prefix}calendar_contribution must be numeric 0.0, got {cal_c!r}"
    )
    assert bd.get("calendar_score") is None, f"{prefix}calendar_score must be None, got {bd}"
    assert bd.get("calendar_label_he") is None, f"{prefix}calendar_label_he must be None, got {bd}"
    assert bd.get("calendar_label_en") is None, f"{prefix}calendar_label_en must be None, got {bd}"

    # Itinerary fields
    itin = proposal.get("itinerary")
    assert isinstance(itin, dict), f"{prefix}Expected dict itinerary, got {itin!r}"
    assert itin.get("is_one_way") is True, f"{prefix}itinerary.is_one_way must be True"
    assert itin.get("one_way_direction") == dir_u, (
        f"{prefix}itinerary.one_way_direction={itin.get('one_way_direction')!r} != {dir_u!r}"
    )
    assert itin.get("flight_date") == expected_date, (
        f"{prefix}itinerary.flight_date={itin.get('flight_date')!r} != {expected_date!r}"
    )
    assert itin.get("bonus_direction_coverage") == expected_cov, (
        f"{prefix}itinerary.bonus_direction_coverage={itin.get('bonus_direction_coverage')!r} != {expected_cov!r}"
    )
    assert itin.get("trip_nights") is None, f"{prefix}itinerary.trip_nights must be None, got {itin.get('trip_nights')!r}"

    out_legs = itin.get("outbound_legs")
    in_legs = itin.get("inbound_legs")
    assert isinstance(out_legs, list), f"{prefix}outbound_legs must be a list, got {out_legs!r}"
    assert isinstance(in_legs, list), f"{prefix}inbound_legs must be a list, got {in_legs!r}"
    if dir_u == "OUTBOUND":
        assert itin.get("departure_date") == expected_date, f"{prefix}departure_date mismatch: {itin.get('departure_date')!r}"
        assert itin.get("return_date") is None, f"{prefix}return_date must be None for OUTBOUND_ONLY"
        assert len(out_legs) == 1, f"{prefix}Expected 1 outbound leg, got {len(out_legs)}"
        assert in_legs == [], f"{prefix}Expected empty inbound_legs for OUTBOUND_ONLY, got {in_legs}"
        out_seats = itin.get("outbound_bonus_seats")
        assert _is_real_int(out_seats) and out_seats >= 1, (
            f"{prefix}outbound_bonus_seats must be int >= 1, got {out_seats!r}"
        )
        assert itin.get("inbound_bonus_seats") is None, f"{prefix}inbound_bonus_seats must be None for OUTBOUND_ONLY"
    else:
        assert itin.get("departure_date") is None, f"{prefix}departure_date must be None for INBOUND_ONLY"
        assert itin.get("return_date") == expected_date, f"{prefix}return_date mismatch: {itin.get('return_date')!r}"
        assert out_legs == [], f"{prefix}Expected empty outbound_legs for INBOUND_ONLY, got {out_legs}"
        assert len(in_legs) == 1, f"{prefix}Expected 1 inbound leg, got {len(in_legs)}"
        assert itin.get("outbound_bonus_seats") is None, f"{prefix}outbound_bonus_seats must be None for INBOUND_ONLY"
        in_seats = itin.get("inbound_bonus_seats")
        assert _is_real_int(in_seats) and in_seats >= 1, (
            f"{prefix}inbound_bonus_seats must be int >= 1, got {in_seats!r}"
        )

    assert itin.get("min_points_basis") in ("ONE_WAY", None), (
        f"{prefix}Unexpected min_points_basis: {itin.get('min_points_basis')!r}"
    )

    for url_key in ("elal_google_flights_url", "elal_google_flights_single_adult_url"):
        gurl = str(itin.get(url_key) or "")
        decoded = unquote_plus(gurl).lower()
        assert "one way" in decoded, f"{prefix}Expected one-way Google Flights query in {url_key}, got {gurl!r}"
        assert expected_date in decoded, f"{prefix}Expected flight_date {expected_date} in {url_key}, got {gurl!r}"
        iso_dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", decoded)
        assert iso_dates == [expected_date], (
            f"{prefix}Expected {url_key} to contain ONLY [{expected_date!r}] (no 2nd fabricated date), got {iso_dates}: {gurl!r}"
        )


# ---------------------------------------------------------------------------
# R5 Static Invariant Assertion Helpers
# ---------------------------------------------------------------------------
def assert_data_db_unchanged() -> None:
    """Assert `data/` contains ONLY `vacation_planner.db` (zero -wal/-shm) and exact SHA-256."""
    data_dir = REPO_ROOT / "data"
    entries = sorted(p.name for p in data_dir.iterdir())
    assert entries == ["vacation_planner.db"], f"Unexpected files in data/: {entries}"
    digest = hashlib.sha256((data_dir / "vacation_planner.db").read_bytes()).hexdigest()
    assert digest == DATA_DB_EXPECTED_SHA256, (
        f"data/vacation_planner.db SHA-256 drifted! got {digest}, expected {DATA_DB_EXPECTED_SHA256}"
    )


def assert_app_css_invariants() -> None:
    """Enforce all hard `frontend/src/styles/app.css` rules (R5 + test_ux_simplification_e2e parity)."""
    css = (REPO_ROOT / "frontend/src/styles/app.css").read_text(encoding="utf-8")
    bad_tokens = re.findall(r"(?i)(left|right|ellipsis)", css)
    assert bad_tokens == [], f"Forbidden directional/ellipsis tokens in app.css: {bad_tokens[:10]}"

    max_width_hits = re.findall(r"@media[^{]*max-width", css, re.I)
    assert max_width_hits == [], f"Forbidden @media max-width in app.css: {max_width_hits}"

    min_widths = [int(m) for m in re.findall(r"@media\s*\(\s*min-width\s*:\s*(\d+)px\s*\)", css)]
    assert min_widths == EXPECTED_APP_CSS_MIN_WIDTHS, (
        f"app.css @media (min-width) breakpoints drifted: got {min_widths}, expected {EXPECTED_APP_CSS_MIN_WIDTHS}"
    )
    assert min_widths == sorted(min_widths) and len(min_widths) == len(set(min_widths)), (
        f"app.css @media (min-width) must be strictly ascending: {min_widths}"
    )

    shell_selectors = {m.group(0).strip() for m in re.finditer(r"[^\n{};]*dashboard-shell[^\n{};]*", css)}
    assert shell_selectors == {".dashboard-shell"}, (
        f"Unexpected dashboard-shell selector variants in app.css: {shell_selectors}"
    )

    # `#zone-profile[data-sheet-view="travelers"]` must appear ONLY inside `@media (min-width: 1180px)`
    travelers_sel = '#zone-profile[data-sheet-view="travelers"]'
    if travelers_sel in css:
        media_1180_idx = css.find("@media (min-width: 1180px)")
        assert media_1180_idx != -1, "Missing @media (min-width: 1180px) block in app.css"
        # Walk brace depth from media_1180_idx to locate its closing brace
        depth = 0
        started = False
        end_idx = len(css)
        for i in range(media_1180_idx, len(css)):
            ch = css[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    end_idx = i
                    break
        before_1180 = css[:media_1180_idx]
        after_1180 = css[end_idx + 1 :]
        assert travelers_sel not in before_1180 and travelers_sel not in after_1180, (
            f"{travelers_sel} must appear strictly inside @media (min-width: 1180px)"
        )


def assert_forbidden_tokens_absent() -> None:
    """Enforce exact forbidden-token regexes across all 7 client files + index.html i18n leaf pairing."""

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
    for rel in FORBIDDEN_CLIENT_FILES:
        path = REPO_ROOT / rel
        assert path.exists(), f"Expected client asset {rel} to exist"
        txt = path.read_text(encoding="utf-8")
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
                    f"Unexpected '(ANYWHERE)' outside admin telemetry in m6_features.js: {ln!r}"
                )


# ---------------------------------------------------------------------------
# Browser Viewport, Locale & Clean-State Helpers
# ---------------------------------------------------------------------------
def apply_viewport(
    browser: OneWayCDPSession,
    width: int,
    height: int,
    *,
    mobile: bool = False,
    dpr: int = 1,
    ensure_results_tab: bool = False,
) -> None:
    """Apply viewport + touch emulation and optionally switch mobile dock to Results tab."""
    browser.set_viewport(width, height, mobile=mobile, dpr=dpr)
    cdp_enable_touch(browser, enabled=mobile)
    browser.pump(300)
    if mobile and ensure_results_tab:
        tab = browser.eval("document.querySelector('#dashboard-shell')?.getAttribute('data-mobile-tab') || ''")
        if tab != "results" and browser.vis("#btn-mobile-dock-results"):
            browser.real_click("#btn-mobile-dock-results", after_ms=300)


def settle_and_assert_clean_ow(
    browser: OneWayCDPSession,
    *,
    expected_dir: str = "rtl",
    expected_lang: Optional[str] = None,
    context: str = "",
) -> None:
    """Settle rendering, assert 0 JS errors, 0 horizontal overflow, exact dir/lang, and 0 external requests."""
    cdp_settle_and_assert_clean(
        browser,
        expected_dir=expected_dir,
        expected_lang=expected_lang,
        context=context,
    )
    assert browser.external_requests == [], (
        f"[{context}] External network requests detected: {browser.external_requests}"
    )


def switch_locale_and_assert(
    browser: OneWayCDPSession,
    target_lang: Literal["he", "en"],
    *,
    context: str = "",
) -> None:
    """Toggle UI locale via real UI controls until `lang == target_lang` and matching `dir`."""
    expected_dir = "rtl" if target_lang == "he" else "ltr"
    cur_lang = browser.eval("document.documentElement.lang || 'he'")
    if cur_lang != target_lang:
        toggle_locale_via_ui(browser)
        browser.wait_until(
            f"document.documentElement.lang === {json.dumps(target_lang)} && document.documentElement.dir === {json.dumps(expected_dir)}",
            f"locale switch to {target_lang}/{expected_dir}",
            timeout_ms=8000,
        )
    settle_and_assert_clean_ow(
        browser,
        expected_dir=expected_dir,
        expected_lang=target_lang,
        context=context or f"switch_locale_{target_lang}",
    )


def run_browser_search_and_wait_cards(
    browser: OneWayCDPSession,
    *,
    dep_date: str = SUKKOT_SEARCH_DEP,
    ret_date: str = SUKKOT_INBOUND_DATE,
    dest_value: Optional[str] = "ANYWHERE",
    flex_days: str = "0",
    min_cards: int = 1,
) -> None:
    """Run SPECIFIC_DATES search in browser (handling dedicated view & mobile Search tab if needed) and wait for cards."""
    if browser.vis("#m6-btn-back-to-search"):
        browser.real_click("#m6-btn-back-to-search", after_ms=300)
    if not browser.vis("#btn-run-search") and browser.vis("#btn-mobile-dock-search"):
        browser.real_click("#btn-mobile-dock-search", after_ms=250)
    run_specific_search_in_browser(
        browser,
        dep_date=dep_date,
        ret_date=ret_date,
        dest_value=dest_value,
        flex_days=flex_days,
        wait_for_cards=True,
    )
    browser.wait_until(
        f"document.querySelectorAll('#proposals-container .proposal-card').length >= {int(min_cards)}",
        f"at least {min_cards} proposal cards rendered",
        timeout_ms=12000,
    )
    browser.pump(300)


# ---------------------------------------------------------------------------
# Opaque-Box Resilient One-Way Card DOM / Computed-Style / Arrow Inspector
# ---------------------------------------------------------------------------
def card_selector_for(dest_iata: str, bonus_direction: Optional[str] = None) -> str:
    """Return stable opaque-box selector for a proposal card."""
    sel = f"#proposals-container .proposal-card[data-destination-iata='{dest_iata.upper()}']"
    if bonus_direction:
        sel += f"[data-bonus-directions='{bonus_direction.lower()}']"
    return sel


def inspect_oneway_card_dom(
    browser: OneWayCDPSession,
    *,
    dest_iata: str,
    bonus_direction: Literal["inbound", "outbound"],
) -> dict[str, Any]:
    """Collect comprehensive opaque-box DOM, visible innerText, computed-style, dot/line & arrow telemetry."""
    sel = card_selector_for(dest_iata, bonus_direction)
    js = f"""
    (() => {{
      const card = document.querySelector({json.dumps(sel)});
      if (!card) return {{ found: false, selector: {json.dumps(sel)} }};

      const norm = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
      const parseRgb = (c) => {{
        const m = String(c || '').match(/rgba?\\(\\s*([\\d.]+)\\s*,\\s*([\\d.]+)\\s*,\\s*([\\d.]+)(?:\\s*,\\s*([\\d.]+))?\\s*\\)/);
        if (!m) return null;
        const r = Number(m[1]), g = Number(m[2]), b = Number(m[3]);
        const a = m[4] === undefined ? 1 : Number(m[4]);
        const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        return {{ r, g, b, a, lum }};
      }};
      const effOpacity = (el) => {{
        let op = 1;
        let cur = el;
        while (cur && cur !== card.parentElement) {{
          const cs = getComputedStyle(cur);
          const rawOp = parseFloat(cs.opacity);
          op *= Number.isNaN(rawOp) ? 1 : rawOp;
          cur = cur.parentElement;
        }}
        return op;
      }};
      const rectObj = (el) => {{
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return {{ x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom }};
      }};
      const isVis = (el) => {{
        if (!el) return false;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }};
      const getScaleXSign = (node) => {{
        if (!node) return 1;
        const tf = getComputedStyle(node).transform || 'none';
        const m3 = tf.match(/matrix3d\\(([^)]+)\\)/);
        if (m3) {{
          const a = parseFloat(m3[1].split(',')[0]);
          if (!Number.isNaN(a) && a < 0) return -1;
          return 1;
        }}
        const m = tf.match(/matrix\\(([^)]+)\\)/);
        if (m) {{
          const a = parseFloat(m[1].split(',')[0]);
          if (!Number.isNaN(a) && a < 0) return -1;
        }}
        return 1;
      }};
      const pseudoText = (el, pseudo) => {{
        const c = getComputedStyle(el, pseudo).content || '';
        if (!c || c === 'none' || c === 'normal') return '';
        return norm(c.replace(/^["']|["']$/g, ''));
      }};

      const topBar = card.querySelector('.proposal-top-bar');
      const headerText = topBar ? norm(topBar.innerText) : '';
      const headerBadgeTexts = topBar
        ? Array.from(topBar.querySelectorAll('span, div, p'))
            .filter((el) => isVis(el) && !el.closest('button') && !el.querySelector('button') && el.children.length === 0)
            .map((el) => norm(el.innerText))
            .filter(Boolean)
        : [];

      const routeBar = card.querySelector('.boarding-route-bar');
      const rawEndpoints = routeBar ? Array.from(routeBar.querySelectorAll('.route-endpoint')) : [];

      const inspectEndpoint = (ep) => {{
        if (!ep) return null;
        const cityEl = ep.querySelector('.route-city, .route-empty-city') || ep.firstElementChild;
        const cityCs = cityEl ? getComputedStyle(cityEl) : null;
        const cityRgb = cityCs ? parseRgb(cityCs.color) : null;
        const cityAlpha = cityRgb ? cityRgb.a : 1;

        // Check if any non-button element inside endpoint (including endpoint itself) uses dashed border
        const nodes = [ep, ...Array.from(ep.querySelectorAll('*'))].filter((n) => !n.closest('button') && n.tagName !== 'BUTTON');
        const hasDashedBorderOnNonButtons = nodes.some((n) => {{
          const cs = getComputedStyle(n);
          const styles = [cs.borderTopStyle, cs.borderBottomStyle, cs.borderInlineStartStyle, cs.borderInlineEndStyle];
          const widths = [parseFloat(cs.borderTopWidth), parseFloat(cs.borderBottomWidth), parseFloat(cs.borderInlineStartWidth), parseFloat(cs.borderInlineEndWidth)];
          return styles.some((st, idx) => (st === 'dashed' || st === 'dotted') && widths[idx] >= 1);
        }});

        // Visible text excluding any alert trigger button inside this endpoint
        const btns = Array.from(ep.querySelectorAll('button')).filter(isVis);
        const btnTexts = btns.map((b) => norm(b.innerText));
        let fullText = norm(ep.innerText);
        let textNoBtns = fullText;
        for (const bt of btnTexts) {{
          if (bt) textNoBtns = norm(textNoBtns.replace(bt, ' '));
        }}

        const alertBtn = btns.find((b) => !b.matches('.btn-save-favorite, .btn-card-more, .btn-share-plan, .btn-elal-book, .btn-booking-guide')) || null;
        const seatChip = ep.querySelector('.route-seat-chip');
        const isoDates = (textNoBtns.match(/\\b20\\d\\d-\\d\\d-\\d\\d\\b/g) || []);
        return {{
          rect: rectObj(ep),
          cityText: cityEl ? norm(cityEl.innerText) : '',
          cityColor: cityCs ? cityCs.color : '',
          cityAlpha,
          cityLuminance: cityRgb ? cityRgb.lum : 0,
          cityEffectiveOpacity: cityEl ? (effOpacity(cityEl) * cityAlpha) : 1,
          hasDashedBorderOnNonButtons,
          visibleText: fullText,
          visibleTextExcludingAlertBtn: textNoBtns,
          hasSeatChip: Boolean(seatChip && isVis(seatChip)),
          seatChipText: (seatChip && isVis(seatChip)) ? norm(seatChip.innerText) : '',
          isoDates,
          alertTriggerText: alertBtn ? norm(alertBtn.innerText) : '',
          alertTriggerRect: alertBtn ? rectObj(alertBtn) : null,
        }};
      }};

      const endpoints = rawEndpoints.map(inspectEndpoint);

      // Middle arc pill, dots, segments & directional arrow inspection
      const arcTrack = card.querySelector('.route-arc-track, .route-arc-Track') || routeBar;
      const pillEl = card.querySelector('.route-nights-pill') || (arcTrack ? arcTrack.querySelector('[class*="pill"]') : null);
      const pillText = pillEl ? norm(pillEl.innerText) : '';

      const arcLine = card.querySelector('.route-arc-line');
      const arcChildren = arcLine ? Array.from(arcLine.children).filter(isVis) : [];
      const arrowGlyphRx = /[→➔➜▸▶⟶›»>←◂◀⟵‹«<]/;
      const inspectArcChild = (el) => {{
        const cs = getComputedStyle(el);
        const bg = parseRgb(cs.backgroundColor);
        const bTop = parseRgb(cs.borderTopColor);
        const bCol = parseRgb(cs.borderColor);
        const oCol = parseRgb(cs.outlineColor);

        // Strict innerText (never raw textContent fallback) + ::before/::after pseudo content
        const ownInner = norm(el.innerText);
        const pseudoParts = [pseudoText(el, '::before'), pseudoText(el, '::after')];
        for (const desc of Array.from(el.querySelectorAll('*')).filter(isVis)) {{
          pseudoParts.push(pseudoText(desc, '::before'), pseudoText(desc, '::after'));
        }}
        const txt = norm([ownInner, ...pseudoParts].filter(Boolean).join(' '));
        const r = rectObj(el);
        const tf = cs.transform || 'none';

        const svgEl = el.tagName.toLowerCase() === 'svg' ? el : el.querySelector('svg');
        const hasSvg = Boolean(svgEl && isVis(svgEl));
        const arrowChild = hasSvg
          ? svgEl
          : (el.querySelector('.route-arc-arrow, [data-arrow-dir], [data-dir]') ||
             Array.from(el.querySelectorAll('*')).find((d) => isVis(d) && arrowGlyphRx.test(norm(d.innerText))) ||
             el);
        let scaleXSign = 1;
        let cur = arrowChild;
        while (cur && cur !== arcLine) {{
          scaleXSign *= getScaleXSign(cur);
          cur = cur.parentElement;
        }}
        if (arcLine) {{
          scaleXSign *= getScaleXSign(arcLine);
        }}

        const sideStyles = [cs.borderTopStyle, cs.borderBottomStyle, cs.borderInlineStartStyle, cs.borderInlineEndStyle];
        const sideWidths = [
          parseFloat(cs.borderTopWidth || '0'),
          parseFloat(cs.borderBottomWidth || '0'),
          parseFloat(cs.borderInlineStartWidth || '0'),
          parseFloat(cs.borderInlineEndWidth || '0'),
        ];
        let effectiveBorderWidth = 0;
        let effectiveBorderStyle = 'none';
        for (let i = 0; i < sideStyles.length; i += 1) {{
          if (sideStyles[i] && sideStyles[i] !== 'none' && sideWidths[i] > effectiveBorderWidth) {{
            effectiveBorderWidth = sideWidths[i];
            effectiveBorderStyle = sideStyles[i];
          }}
        }}

        const svgHtml = hasSvg ? svgEl.outerHTML.slice(0, 1000) : '';
        const dataDir =
          el.getAttribute('data-arrow-dir') ||
          el.getAttribute('data-dir') ||
          el.getAttribute('data-direction') ||
          (arrowChild && (arrowChild.getAttribute('data-arrow-dir') || arrowChild.getAttribute('data-dir') || arrowChild.getAttribute('data-direction'))) ||
          '';
        return {{
          tag: el.tagName.toLowerCase(),
          cls: String(el.className || ''),
          text: txt,
          rect: r,
          opacity: effOpacity(el),
          bg,
          borderTopStyle: cs.borderTopStyle,
          borderTopWidth: parseFloat(cs.borderTopWidth || '0'),
          borderTopColor: bTop,
          borderWidth: effectiveBorderWidth,
          borderStyle: effectiveBorderStyle,
          borderColor: bCol,
          outlineStyle: cs.outlineStyle || 'none',
          outlineWidth: parseFloat(cs.outlineWidth || '0'),
          outlineColor: oCol,
          boxShadow: cs.boxShadow || 'none',
          backgroundImage: cs.backgroundImage || 'none',
          transform: tf,
          scaleXSign,
          dataDir,
          hasSvg,
          svgHtml,
        }};
      }};
      const arcParts = arcChildren.map(inspectArcChild);

      // Bottom metrics strip & side stub
      const factsStrip = card.querySelector('.pass-facts-strip, .oneway-narrow-facts, [data-oneway-facts="true"]');
      const factsText = factsStrip ? norm(factsStrip.innerText) : '';
      const hasWorkdaysKpi = Boolean(card.querySelector('[data-kpi="workdays-cost"], [data-kpi="workdays"]'));
      const hasSchoolKpi = Boolean(card.querySelector('[data-kpi="school-fit"]'));
      const minPointsEl = card.querySelector('.min-points-ticket');
      const minPointsScope = minPointsEl ? (minPointsEl.getAttribute('data-scope') || '') : '';
      const minPointsText = minPointsEl ? norm(minPointsEl.innerText) : '';

      const stub = card.querySelector('.proposal-pass-stub');
      const hasCtosBadge = Boolean(card.querySelector('.stub-ctos-badge'));
      const ctosValEl = card.querySelector('.stub-ctos-badge .stub-ctos-score-val, .stub-ctos-score-val');
      const ctosText = ctosValEl ? norm(ctosValEl.innerText) : '';
      const statusPillEl = card.querySelector('.stub-oneway-status-pill');
      const statusPillText = statusPillEl ? norm(statusPillEl.innerText) : '';
      const statusPillVisible = Boolean(statusPillEl && isVis(statusPillEl));
      const statusPillAttr = statusPillEl ? (statusPillEl.getAttribute('data-oneway-status') || '') : '';
      const weatherEl = stub ? stub.querySelector('.stub-weather-card') : null;
      const weatherCardVisible = Boolean(weatherEl && isVis(weatherEl));
      const stubText = stub ? norm(stub.innerText) : '';
      const bookBtn = card.querySelector('a.btn-elal-book[data-elal-book-link="true"]');

      const cardRect = rectObj(card);
      const routeBarRect = rectObj(routeBar);

      return {{
        found: true,
        selector: {json.dumps(sel)},
        dir: document.documentElement.dir,
        lang: document.documentElement.lang,
        cardRect,
        cardScrollW: card.scrollWidth,
        cardClientW: card.clientWidth,
        routeBarRect,
        routeBarScrollW: routeBar ? routeBar.scrollWidth : 0,
        routeBarClientW: routeBar ? routeBar.clientWidth : 0,
        cardText: norm(card.innerText),
        headerText,
        headerBadgeTexts,
        endpoints,
        pillText,
        arcLineRect: rectObj(arcLine),
        arcParts,
        factsText,
        hasWorkdaysKpi,
        hasSchoolKpi,
        minPointsScope,
        minPointsText,
        hasCtosBadge,
        ctosText,
        statusPillText,
        statusPillVisible,
        statusPillAttr,
        weatherCardVisible,
        stubText,
        bookHref: bookBtn ? (bookBtn.getAttribute('href') || '') : '',
      }};
    }})()
    """
    return browser.eval(js)


def _num_or(mapping: dict[str, Any], key: str, default: float) -> float:
    """Explicit None-safe numeric extraction (NEVER treats 0 or 0.0 as falsy)."""
    val = mapping.get(key)
    return default if val is None else float(val)


def _is_dot_solid(part: dict[str, Any]) -> Optional[bool]:
    """Return True if an arc endpoint dot is visually solid, False if hollow, None if undetermined."""
    txt = str(part.get("text") or "")
    if any(ch in txt for ch in ("○", "◌", "◯", "◦")):
        return False
    if any(ch in txt for ch in ("●", "•", "⬤")):
        return True
    bg = part.get("bg") or {}
    bg_a = _num_or(bg, "a", 0.0)
    bg_lum = _num_or(bg, "lum", 255.0)

    bw = _num_or(part, "borderWidth", _num_or(part, "borderTopWidth", 0.0))
    b_style = str(part.get("borderStyle") or part.get("borderTopStyle") or "solid").lower()
    b_col = part.get("borderColor") or part.get("borderTopColor") or {}
    b_a = _num_or(b_col, "a", 1.0) if b_col else 1.0
    has_border = (bw >= 1.0) and (b_style != "none") and (b_a >= 0.15)

    ow = _num_or(part, "outlineWidth", 0.0)
    o_style = str(part.get("outlineStyle") or "none").lower()
    o_col = part.get("outlineColor") or {}
    o_a = _num_or(o_col, "a", 1.0) if o_col else 1.0
    has_outline = (ow >= 1.0) and (o_style != "none") and (o_a >= 0.15)

    box_shadow = str(part.get("boxShadow") or "none").strip().lower()
    has_ring_shadow = box_shadow not in ("", "none")

    # Hollow dot: transparent or near-white fill with visible border / outline / box-shadow ring
    if (has_border or has_outline or has_ring_shadow) and (bg_a < 0.2 or bg_lum > 235.0):
        return False
    # Solid dot: opaque non-white fill (including pure black lum == 0.0)
    if bg_a >= 0.5 and bg_lum < 220.0:
        return True
    return None


def _parse_gradient_stops(bg_img: str) -> tuple[bool, Optional[float], Optional[float]]:
    """Inspect CSS gradient color stops.

    Returns (is_faded_gradient, avg_alpha, avg_luminance).
    A gradient is considered faded if it contains `transparent` or any color stop with alpha < 0.5.
    """
    low = bg_img.lower()
    has_transparent = "transparent" in low
    stops: list[tuple[float, float]] = []  # (alpha, luminance)
    for m in re.finditer(
        r"rgba?\(\s*([\d.]+)\s*[,\s]\s*([\d.]+)\s*[,\s]\s*([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)",
        low,
    ):
        r, g, b = float(m.group(1)), float(m.group(2)), float(m.group(3))
        a_raw = m.group(4)
        if a_raw is None:
            a = 1.0
        elif a_raw.endswith("%"):
            a = float(a_raw[:-1]) / 100.0
        else:
            a = float(a_raw)
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        stops.append((max(0.0, min(1.0, a)), lum))
    if has_transparent:
        stops.append((0.0, 255.0))
    if not stops:
        return (True, None, None)
    is_faded = has_transparent or any(a < 0.5 for a, _ in stops)
    avg_a = sum(a for a, _ in stops) / len(stops)
    avg_lum = sum(lum for _, lum in stops) / len(stops)
    return (is_faded, avg_a, avg_lum)


def _segment_strength(part: dict[str, Any]) -> tuple[bool, float]:
    """Return (is_solid_style, visual_strength_score) for a line segment element."""
    bt_style = str(part.get("borderTopStyle") or "none").lower()
    bt_width = _num_or(part, "borderTopWidth", 0.0)
    uses_border_top = (bt_style != "none") and (bt_width > 0.0)
    b_style = bt_style if uses_border_top else str(part.get("borderStyle") or "none").lower()
    bg_img = str(part.get("backgroundImage") or "none")
    op = _num_or(part, "opacity", 1.0)
    if uses_border_top and part.get("borderTopColor"):
        col = part["borderTopColor"]
    else:
        col = part.get("bg") or {}
    alpha = _num_or(col, "a", 1.0) if col else 0.0
    lum = _num_or(col, "lum", 128.0) if col else 255.0

    has_gradient = "gradient" in bg_img.lower()
    gradient_is_faded = False
    if has_gradient:
        gradient_is_faded, grad_a, grad_lum = _parse_gradient_stops(bg_img)
        if grad_a is not None and grad_lum is not None and alpha <= 0.05:
            alpha = grad_a
            lum = grad_lum

    is_faded_style = b_style in ("dashed", "dotted") or gradient_is_faded
    # Darker / higher opacity / higher alpha = higher visual strength (0.0 preserved accurately)
    strength = (op * alpha) * (1.0 - min(lum, 255.0) / 300.0)
    return (not is_faded_style, strength)


def _parse_svg_path_subpaths(d_attr: str) -> list[list[tuple[float, float]]]:
    """Parse SVG `<path d='...'>` into lists of (x, y) coordinates per subpath."""
    tokens = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|-?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?", d_attr)
    subpaths: list[list[tuple[float, float]]] = []
    cur_sub: list[tuple[float, float]] = []
    x, y = 0.0, 0.0
    sx, sy = 0.0, 0.0
    cmd = ""
    i = 0

    def _is_cmd(tok: str) -> bool:
        return len(tok) == 1 and tok.isalpha()

    while i < len(tokens):
        if _is_cmd(tokens[i]):
            cmd = tokens[i]
            i += 1
            if cmd in ("Z", "z"):
                if cur_sub:
                    x, y = sx, sy
                    cur_sub.append((x, y))
                continue
        if not cmd:
            break
        if cmd in ("M", "m"):
            if i + 1 >= len(tokens):
                break
            nx, ny = float(tokens[i]), float(tokens[i + 1])
            i += 2
            if cmd == "m":
                x += nx
                y += ny
            else:
                x, y = nx, ny
            sx, sy = x, y
            if cur_sub:
                subpaths.append(cur_sub)
            cur_sub = [(x, y)]
            cmd = "l" if cmd == "m" else "L"
        elif cmd in ("L", "l", "T", "t"):
            if i + 1 >= len(tokens):
                break
            nx, ny = float(tokens[i]), float(tokens[i + 1])
            i += 2
            if cmd.islower():
                x += nx
                y += ny
            else:
                x, y = nx, ny
            cur_sub.append((x, y))
        elif cmd in ("H", "h"):
            nx = float(tokens[i])
            i += 1
            x = (x + nx) if cmd == "h" else nx
            cur_sub.append((x, y))
        elif cmd in ("V", "v"):
            ny = float(tokens[i])
            i += 1
            y = (y + ny) if cmd == "v" else ny
            cur_sub.append((x, y))
        elif cmd in ("Q", "q", "S", "s"):
            if i + 3 >= len(tokens):
                break
            nx, ny = float(tokens[i + 2]), float(tokens[i + 3])
            i += 4
            if cmd.islower():
                x += nx
                y += ny
            else:
                x, y = nx, ny
            cur_sub.append((x, y))
        elif cmd in ("C", "c"):
            if i + 5 >= len(tokens):
                break
            nx, ny = float(tokens[i + 4]), float(tokens[i + 5])
            i += 6
            if cmd.islower():
                x += nx
                y += ny
            else:
                x, y = nx, ny
            cur_sub.append((x, y))
        elif cmd in ("A", "a"):
            if i + 6 >= len(tokens):
                break
            nx, ny = float(tokens[i + 5]), float(tokens[i + 6])
            i += 7
            if cmd.islower():
                x += nx
                y += ny
            else:
                x, y = nx, ny
            cur_sub.append((x, y))
        else:
            i += 1
    if cur_sub:
        subpaths.append(cur_sub)
    return subpaths


def _direction_from_points(pts: list[tuple[float, float]]) -> Optional[int]:
    """Infer +1 (rightward) or -1 (leftward) arrow orientation from polygon/path vertices."""
    if len(pts) < 3:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max_x - min_x
    span_y = max_y - min_y
    if span_x < 1e-6 or span_y < 1e-6:
        return None
    eps_x = max(1e-3, span_x * 0.08)
    left_ys = [y for x, y in pts if x <= min_x + eps_x]
    right_ys = [y for x, y in pts if x >= max_x - eps_x]
    left_spread = (max(left_ys) - min(left_ys)) if left_ys else 0.0
    right_spread = (max(right_ys) - min(right_ys)) if right_ys else 0.0
    # A sharp arrow tip has strictly smaller vertical spread than its flared tail/base
    if right_spread + 1e-3 < left_spread:
        return +1
    if left_spread + 1e-3 < right_spread:
        return -1
    # Tie-break via arrowhead wings (vertices farthest vertically from center)
    y_mid = (min_y + max_y) / 2.0
    wings = [x for x, y in pts if abs(y - y_mid) >= 0.35 * span_y]
    if wings:
        wings_x = sum(wings) / len(wings)
        dist_right = abs(max_x - wings_x)
        dist_left = abs(min_x - wings_x)
        if dist_right + 1e-3 < dist_left:
            return +1
        if dist_left + 1e-3 < dist_right:
            return -1
    return None


def _svg_arrow_base_direction(svg_html: str) -> Optional[int]:
    """Determine +1 (rightward) or -1 (leftward) orientation of an inline `<svg>` arrow from its geometry."""
    if not svg_html:
        return None
    # 1. Explicit data-arrow-dir / data-dir attribute on SVG or inner element
    attr_m = re.search(r'data-(?:arrow-)?dir(?:ection)?\s*=\s*["\']([^"\']+)["\']', svg_html, re.I)
    if attr_m:
        val = attr_m.group(1).strip().lower()
        if val in ("ltr", "forward", "east", "pos", "right"):
            return +1
        if val in ("rtl", "back", "west", "neg", "left"):
            return -1

    # Inline SVG transform attribute flip on INNER elements (e.g., <g transform="scale(-1, 1)">
    # or <path transform="rotate(180 ...)">). Strip the outer <svg ...> opening tag first because
    # Chrome's getComputedStyle(svgEl).transform already reflects outer <svg transform="..."> in scaleXSign.
    inner_svg_html = re.sub(r"^\s*<svg\b[^>]*>", "", svg_html, count=1, flags=re.I)
    inline_flip = 1
    if re.search(
        r'transform\s*=\s*["\'][^"\']*(?:scale\s*\(\s*-\d|scaleX\s*\(\s*-\d|rotate\s*\(\s*180\b)',
        inner_svg_html,
        re.I,
    ):
        inline_flip = -1

    candidate_subpaths: list[list[tuple[float, float]]] = []
    # 2. Parse <polygon points="..."> / <polyline points="...">
    for pm in re.finditer(r'<(?:polygon|polyline)\b[^>]*\bpoints\s*=\s*["\']([^"\']+)["\']', svg_html, re.I):
        nums = [float(n) for n in re.findall(r"-?(?:\d+\.\d*|\.\d+|\d+)", pm.group(1))]
        pts = [(nums[idx], nums[idx + 1]) for idx in range(0, len(nums) - 1, 2)]
        if len(pts) >= 3:
            candidate_subpaths.append(pts)

    # 3. Parse <path d="...">
    for dm in re.finditer(r'<path\b[^>]*\bd\s*=\s*["\']([^"\']+)["\']', svg_html, re.I):
        for sub in _parse_svg_path_subpaths(dm.group(1)):
            if len(sub) >= 3:
                candidate_subpaths.append(sub)

    if not candidate_subpaths:
        return None

    # Prefer the subpath with the largest vertical span (the arrowhead/chevron, not a flat horizontal shaft)
    candidate_subpaths.sort(
        key=lambda sub: (max(y for _, y in sub) - min(y for _, y in sub), len(sub)),
        reverse=True,
    )
    for sub in candidate_subpaths:
        d = _direction_from_points(sub)
        if d is not None:
            return d * inline_flip
    return None


def _detect_visual_arrow_sign(arc_parts: list[dict[str, Any]]) -> Optional[int]:
    """Return +1 for visually rightward arrow, -1 for visually leftward arrow, or None."""
    right_glyphs = ("→", "➔", "➜", "▸", "▶", "⟶", "›", "»", ">")
    left_glyphs = ("←", "◂", "◀", "⟵", "‹", "«", "<")
    for p in arc_parts:
        txt = str(p.get("text") or "")
        raw_sign = p.get("scaleXSign")
        sign = 1 if raw_sign is None else int(raw_sign)
        if any(g in txt for g in right_glyphs):
            return +1 * sign
        if any(g in txt for g in left_glyphs):
            return -1 * sign
        ddir = str(p.get("dataDir") or "").lower()
        if ddir in ("ltr", "forward", "east", "pos", "right"):
            return +1 * sign
        if ddir in ("rtl", "back", "west", "neg", "left"):
            return -1 * sign
    # Inline SVG arrow: parse real path/polygon geometry and apply cumulative CSS scaleXSign
    for p in arc_parts:
        if p.get("hasSvg"):
            raw_sign = p.get("scaleXSign")
            sign = 1 if raw_sign is None else int(raw_sign)
            base_dir = _svg_arrow_base_direction(str(p.get("svgHtml") or ""))
            if base_dir is not None:
                return base_dir * sign
    return None


def assert_variation_b_card(
    browser: OneWayCDPSession,
    *,
    dest_iata: str,
    bonus_direction: Literal["inbound", "outbound"],
    lang: Literal["he", "en"] = "he",
    viewport_mode: Literal["desktop", "mobile"] = "desktop",
    expected_holiday_substr: Optional[str] = None,
    context: str = "",
) -> dict[str, Any]:
    """Opaque-box verification of approved Variation B minimalist one-way card (R2 + R4 trigger)."""
    prefix = f"[{context or f'{dest_iata}:{bonus_direction}:{lang}:{viewport_mode}'}] "
    info = inspect_oneway_card_dom(browser, dest_iata=dest_iata, bonus_direction=bonus_direction)
    assert info.get("found") is True, f"{prefix}Card not found: {info}"

    # 1. Zero horizontal overflow inside card
    assert info["cardScrollW"] <= info["cardClientW"] + 2, (
        f"{prefix}Card internal horizontal overflow: scrollW={info['cardScrollW']} > clientW={info['cardClientW']}"
    )

    # 2. Zero extra one-way badges in header (.proposal-top-bar)
    forbidden_header_tokens = (
        "כיוון אחד", "הלוך בלבד", "חזור בלבד", "אין בונוס",
        "one-way", "one way", "outbound only", "return only", "inbound only", "no bonus",
    )
    header_lower = str(info["headerText"]).lower()
    for tok in forbidden_header_tokens:
        assert tok.lower() not in header_lower, (
            f"{prefix}Extra one-way header badge {tok!r} found in .proposal-top-bar: {info['headerText']!r}"
        )

    # 3. Missing vs Active endpoint anatomy
    endpoints = info["endpoints"]
    assert len(endpoints) == 2, f"{prefix}Expected 2 route endpoints, got {len(endpoints)}"
    ep_from, ep_to = endpoints[0], endpoints[1]
    if bonus_direction == "inbound":
        missing, active = ep_from, ep_to
    else:
        active, missing = ep_from, ep_to

    # Variation B: NO heavy dashed box around missing side
    assert missing["hasDashedBorderOnNonButtons"] is False, (
        f"{prefix}Variation B forbids dashed box around missing endpoint (found dashed border on non-button)"
    )

    # Muted city name on missing side vs active side (factors both element opacity & rgba() alpha)
    miss_op = _num_or(missing, "cityEffectiveOpacity", 1.0)
    act_op = _num_or(active, "cityEffectiveOpacity", 1.0)
    miss_lum = _num_or(missing, "cityLuminance", 0.0)
    act_lum = _num_or(active, "cityLuminance", 0.0)
    opacity_muted = miss_op < act_op - 0.05
    luminance_muted = miss_lum > act_lum + 20.0
    assert opacity_muted or luminance_muted, (
        f"{prefix}Expected muted city name on missing side: "
        f"missing(op={miss_op:.2f}, lum={miss_lum:.1f}) vs "
        f"active(op={act_op:.2f}, lum={act_lum:.1f})"
    )

    # Zero fabricated flight / seat chip / ISO date on missing side
    assert missing["hasSeatChip"] is False, f"{prefix}Missing side must NOT have a seat chip"
    assert missing["isoDates"] == [], f"{prefix}Missing side must NOT contain an ISO date: {missing['isoDates']}"
    miss_txt = str(missing["visibleTextExcludingAlertBtn"])
    for bad in ("טיסה רגילה", "Regular flight", "LY_CASH"):
        assert bad.lower() not in miss_txt.lower(), f"{prefix}Fabricated text {bad!r} in missing side: {miss_txt!r}"
    assert not re.search(r"\bLY\d+\b", miss_txt), f"{prefix}Fabricated flight number in missing side: {miss_txt!r}"
    assert len(miss_txt) >= 4, f"{prefix}Expected visible honest no-bonus copy in missing side, got {miss_txt!r}"

    # Alert trigger present inside missing side
    assert missing["alertTriggerRect"] is not None and missing["alertTriggerText"], (
        f"{prefix}Expected subtle inline alert trigger button inside missing endpoint, got {missing}"
    )

    # 4. Middle arc pill: zero fabricated nights, accurate direction wording
    pill_txt = str(info["pillText"])
    assert not re.search(r"\d+\s*(לילות|לילה|nights?)", pill_txt, re.I), (
        f"{prefix}Fabricated nights leaked into middle pill: {pill_txt!r}"
    )
    if lang == "he":
        expected_dir_word = "חזור" if bonus_direction == "inbound" else "הלוך"
        assert expected_dir_word in pill_txt, f"{prefix}Expected {expected_dir_word!r} in Hebrew pill, got {pill_txt!r}"
    else:
        expected_words = ("return", "inbound") if bonus_direction == "inbound" else ("outbound",)
        assert any(w in pill_txt.lower() for w in expected_words), (
            f"{prefix}Expected one of {expected_words} in English pill, got {pill_txt!r}"
        )

    # Responsive viewport_mode copy proportionality check
    if viewport_mode == "mobile":
        assert "להזמנה נפרדת בתאריך לבחירתך" not in miss_txt, (
            f"{prefix}Verbose desktop subtitle should not appear in mobile viewport: {miss_txt!r}"
        )
        assert "book separately on your dates" not in miss_txt.lower(), (
            f"{prefix}Verbose desktop English subtitle should not appear in mobile viewport: {miss_txt!r}"
        )
        assert len(pill_txt) <= 22, f"{prefix}Expected compact middle pill in mobile mode, got {pill_txt!r}"
        assert len(str(missing["alertTriggerText"])) <= 22, (
            f"{prefix}Expected compact alert trigger in mobile mode, got {missing['alertTriggerText']!r}"
        )
    else:
        assert len(miss_txt) >= 12, (
            f"{prefix}Expected descriptive desktop missing-side copy, got {miss_txt!r}"
        )

    # 5. Unconditional hollow dot on missing side vs solid dot on active side + faded vs solid line segment
    arc_parts = info["arcParts"]
    assert len(arc_parts) >= 5, (
        f"{prefix}Expected at least 5 parts (dot, segment, arrow, segment, dot) inside .route-arc-line, got {len(arc_parts)}: {arc_parts}"
    )
    parts_by_x = sorted(arc_parts, key=lambda p: _num_or(p.get("rect") or {}, "x", 0.0))
    leftmost_part, rightmost_part = parts_by_x[0], parts_by_x[-1]
    from_x = _num_or(ep_from.get("rect") or {}, "x", 0.0)
    to_x = _num_or(ep_to.get("rect") or {}, "x", 0.0)
    if from_x > to_x:
        # RTL layout: ep_from is on the visual right, ep_to is on the visual left
        from_dot, to_dot = rightmost_part, leftmost_part
    else:
        # LTR layout: ep_from is on the visual left, ep_to is on the visual right
        from_dot, to_dot = leftmost_part, rightmost_part

    missing_dot = from_dot if bonus_direction == "inbound" else to_dot
    active_dot = to_dot if bonus_direction == "inbound" else from_dot
    miss_solid = _is_dot_solid(missing_dot)
    act_solid = _is_dot_solid(active_dot)
    assert miss_solid is False and act_solid is True, (
        f"{prefix}Expected hollow missing dot (False) & solid active dot (True), "
        f"got miss_solid={miss_solid!r}, act_solid={act_solid!r} (missing={missing_dot}, active={active_dot})"
    )

    left_seg, right_seg = parts_by_x[1], parts_by_x[-2]
    from_seg, to_seg = (right_seg, left_seg) if from_x > to_x else (left_seg, right_seg)
    missing_seg = from_seg if bonus_direction == "inbound" else to_seg
    active_seg = to_seg if bonus_direction == "inbound" else from_seg
    act_solid_style, act_str = _segment_strength(active_seg)
    miss_solid_style, miss_str = _segment_strength(missing_seg)
    assert (act_solid_style and not miss_solid_style) or (act_str > miss_str + 0.05), (
        f"{prefix}Expected solid active line segment vs faded missing line segment: "
        f"active(solid={act_solid_style}, str={act_str:.3f})={active_seg} vs "
        f"missing(solid={miss_solid_style}, str={miss_str:.3f})={missing_seg}"
    )

    # 6. Exact visual arrow direction in RTL & LTR
    if bonus_direction == "outbound":
        expected_arrow_sign = -1 if to_x < from_x else +1
    else:
        expected_arrow_sign = +1 if from_x > to_x else -1
    detected_sign = _detect_visual_arrow_sign(arc_parts)
    assert detected_sign == expected_arrow_sign, (
        f"{prefix}Directional arrow mismatch ({lang}/{info['dir']}, {bonus_direction}): "
        f"detected={detected_sign}, expected={expected_arrow_sign} (from_x={from_x:.1f}, to_x={to_x:.1f}, arc={arc_parts})"
    )

    # 7. Honest bottom strip & side stub (no workdays, no school days, no regular flight, valid CTOS)
    assert info["hasWorkdaysKpi"] is False, f"{prefix}One-way card must NOT render [data-kpi='workdays-cost'/'workdays']"
    assert info["hasSchoolKpi"] is False, f"{prefix}One-way card must NOT render [data-kpi='school-fit']"
    card_txt = str(info["cardText"])
    for forbidden_metric in (
        "טיסה רגילה", "Regular flight", "LY_CASH",
        "ימי חופש", "חופשת עבודה", "חיסור מבי״ס", "חיסורים מבי״ס",
        "Workdays Off", "School Break Fit", "school day",
    ):
        assert forbidden_metric.lower() not in card_txt.lower(), (
            f"{prefix}Forbidden fabricated metric {forbidden_metric!r} visible in card: {card_txt!r}"
        )
    assert not re.search(r"\b\d+\s*(לילות|לילה|nights?)\b", card_txt, re.I), (
        f"{prefix}Fabricated nights visible in one-way card: {card_txt!r}"
    )

    facts_txt = str(info["factsText"]).strip()
    assert facts_txt, f"{prefix}Expected non-empty bottom facts strip (.pass-facts-strip / .oneway-narrow-facts) on one-way card"
    if lang == "he":
        assert "גמיש" in facts_txt, (
            f"{prefix}Expected flexible trip length ('גמיש') inside bottom facts strip, got {facts_txt!r}"
        )
    else:
        assert "flexible" in facts_txt.lower(), (
            f"{prefix}Expected 'Flexible' trip length inside bottom facts strip, got {facts_txt!r}"
        )
        assert not _HEBREW_RE.search(card_txt), (
            f"{prefix}Hebrew characters leaked into English LTR card: {card_txt!r}"
        )
    # Require flight date / weekday context inside facts strip
    has_date_ctx = bool(
        re.search(
            r"\b\d{1,2}[./-]\d{1,2}\b|\b20\d\d-\d\d-\d\d\b|"
            r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\b|"
            r"\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b|"
            r"\d{1,2}\s+ב?(?:ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)|"
            r"יום\s+[א-ש]|(?:Sun|Mon|Tue|Wed|Thu|Fri|Sat)\b",
            facts_txt,
            re.I,
        )
    )
    assert has_date_ctx, f"{prefix}Expected flight date/weekday context inside bottom facts strip, got {facts_txt!r}"

    if expected_holiday_substr:
        assert expected_holiday_substr.lower() in card_txt.lower(), (
            f"{prefix}Expected holiday context {expected_holiday_substr!r} on card, got {card_txt!r}"
        )

    # Stage 0: estimated points pill is not rendered on one-way cards
    mp_scope = str(info.get("minPointsScope") or "").strip().lower()
    mp_txt = str(info.get("minPointsText") or "").strip()
    assert mp_scope == "" and mp_txt == "", (
        f"{prefix}Estimated points metric must not render on one-way card, got scope={mp_scope!r}, txt={mp_txt!r}"
    )

    # Option A: one-way fallback cards hide numeric .stub-ctos-badge and render calm .stub-oneway-status-pill
    assert info["hasCtosBadge"] is False, (
        f"{prefix}One-way fallback card must NOT render .stub-ctos-badge (Option A), got ctosText={info['ctosText']!r}"
    )
    assert info["ctosText"] == "", (
        f"{prefix}One-way fallback card must NOT render numeric CTOS score, got {info['ctosText']!r}"
    )
    assert info["statusPillVisible"] is True, (
        f"{prefix}Expected visible .stub-oneway-status-pill on one-way fallback card, got {info!r}"
    )
    expected_status_attr = "missing-outbound" if bonus_direction == "inbound" else "missing-return"
    assert info["statusPillAttr"] == expected_status_attr, (
        f"{prefix}Expected data-oneway-status={expected_status_attr!r}, got {info['statusPillAttr']!r}"
    )
    status_pill_txt = str(info.get("statusPillText") or "")
    if lang == "he":
        expected_sub = "ללא הלוך" if bonus_direction == "inbound" else "ללא חזור"
        assert "בונוס בכיוון אחד" in status_pill_txt and expected_sub in status_pill_txt, (
            f"{prefix}Expected HE status pill copy ('בונוס בכיוון אחד' + {expected_sub!r}), got {status_pill_txt!r}"
        )
    else:
        expected_sub = "no outbound" if bonus_direction == "inbound" else "no return"
        assert "one-way bonus" in status_pill_txt.lower() and expected_sub in status_pill_txt.lower(), (
            f"{prefix}Expected EN status pill copy ('One-way bonus' + {expected_sub!r}), got {status_pill_txt!r}"
        )
    assert info["weatherCardVisible"] is True, (
        f"{prefix}Expected weather card (.stub-weather-card) to remain visible on one-way fallback card"
    )
    return info


# ---------------------------------------------------------------------------
# Resilient Missing-Leg Alert Trigger, Compact Modal & Guest Auth Gate Helpers
# ---------------------------------------------------------------------------
def find_missing_leg_alert_trigger_js(dest_iata: str, bonus_direction: Literal["inbound", "outbound"]) -> str:
    """Return JS expression locating the subtle inline alert trigger button on the card's missing side."""
    sel = card_selector_for(dest_iata, bonus_direction)
    missing_idx = 0 if bonus_direction == "inbound" else 1
    return f"""
    (() => {{
      const card = document.querySelector({json.dumps(sel)});
      if (!card) return null;
      const isVis = (el) => {{
        if (!el) return false;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }};
      const excluded = '.btn-save-favorite, .btn-card-more, .btn-share-plan, .btn-elal-book, .btn-booking-guide';
      const eps = Array.from(card.querySelectorAll('.boarding-route-bar .route-endpoint'));
      const ep = eps[{missing_idx}];
      if (ep) {{
        const btn = Array.from(ep.querySelectorAll('button')).find((b) => isVis(b) && !b.matches(excluded));
        if (btn) return btn;
      }}
      const fallback = Array.from(card.querySelectorAll('button[data-one-way-alert-trigger], button[data-missing-leg-alert], button[data-alert-direction], button')).find(
        (b) => isVis(b) && !b.matches(excluded) && /(🔔|התראה|alert)/i.test((b.innerText || b.getAttribute('aria-label') || ''))
      );
      return fallback || null;
    }})()
    """


_FIND_OPEN_ALERT_MODAL_JS = """
(() => {
  const isVis = (el) => {
    if (!el) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const m6Modal = document.querySelector('#m6-overlay-root .m6-modal, #m6-overlay-root [role="dialog"]');
  if (m6Modal && isVis(m6Modal)) return m6Modal;
  const dialogs = Array.from(document.querySelectorAll('[role="dialog"][aria-modal="true"], .modal.is-open, dialog[open]')).filter(isVis);
  const excludedIds = new Set(['booking-handoff-modal', 'share-plan-modal', 'mobile-more-sheet', 'calendar-modal', 'tuesday-deals-modal']);
  return dialogs.find((d) => !excludedIds.has(d.id || '')) || null;
})()
"""


_FIND_ACTION_TOAST_JS = """
(() => {
  const root = document.getElementById('m6-toast-root');
  if (!root) return null;
  const isVis = (el) => {
    if (!el) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const toasts = Array.from(root.querySelectorAll('.m6-toast.is-action-toast, .m6-toast[data-action-toast="true"], .m6-toast')).filter(isVis);
  for (let i = toasts.length - 1; i >= 0; i -= 1) {
    const t = toasts[i];
    if (t.querySelector('button[data-toast-action], .m6-toast-action-btn, button')) return t;
  }
  return null;
})()
"""


def clear_m6_toasts(browser: OneWayCDPSession) -> None:
    """Remove any visible `#m6-toast-root .m6-toast` elements before a fresh 1-click alert trigger."""
    browser.eval(
        """
        (() => {
          const root = document.getElementById('m6-toast-root');
          if (!root) return false;
          root.querySelectorAll('.m6-toast').forEach((el) => {
            if (typeof el._dismissActionToast === 'function') el._dismissActionToast();
            else if (el.parentNode) el.parentNode.removeChild(el);
          });
          return true;
        })()
        """
    )


def wait_for_action_toast(browser: OneWayCDPSession, *, timeout_ms: int = 8000) -> dict[str, Any]:
    """Wait for an interactive action toast inside `#m6-toast-root` and inspect its text & action buttons."""
    browser.wait_until(
        f"Boolean(({_FIND_ACTION_TOAST_JS}))",
        "interactive action toast inside #m6-toast-root",
        timeout_ms=timeout_ms,
    )
    return browser.eval(
        f"""
        (() => {{
          const t = ({_FIND_ACTION_TOAST_JS});
          if (!t) return {{ visible: false, text: '', messageText: '', isError: false, actions: [], hasChange: false, hasUndo: false }};
          const btns = Array.from(t.querySelectorAll('button')).map((b) => ({{
            action: b.getAttribute('data-toast-action') || '',
            text: (b.innerText || b.textContent || '').trim(),
            disabled: Boolean(b.disabled),
          }}));
          const msgEl = t.querySelector('.m6-toast-message');
          const msgText = (msgEl ? (msgEl.innerText || msgEl.textContent) : (t.innerText || t.textContent) || '').trim();
          const fullText = (t.innerText || t.textContent || '').trim();
          const hasChange = btns.some((b) => b.action === 'change' || /שינוי|change/i.test(b.text));
          const hasUndo = btns.some((b) => b.action === 'undo' || /בטל|undo/i.test(b.text));
          const rect = t.getBoundingClientRect();
          return {{
            visible: true,
            text: fullText,
            messageText: msgText,
            isError: t.classList.contains('is-error'),
            actions: btns,
            hasChange,
            hasUndo,
            rect: {{ x: rect.x, y: rect.y, width: rect.width, height: rect.height }},
          }};
        }})()
        """
    )


def click_action_toast_button(
    browser: OneWayCDPSession,
    action: Literal["change", "undo"],
    *,
    timeout_ms: int = 8000,
) -> None:
    """Real-click the 'change' (שינוי) or 'undo' (בטל) action button on the active action toast."""
    label_re = "/שינוי|change/i" if action == "change" else "/בטל|undo/i"
    btn_finder = f"""
    (() => {{
      const t = ({_FIND_ACTION_TOAST_JS});
      if (!t) return null;
      const byAttr = t.querySelector('button[data-toast-action="{action}"]');
      if (byAttr) return byAttr;
      const btns = Array.from(t.querySelectorAll('button'));
      return btns.find((b) => {label_re}.test((b.innerText || b.textContent || '').trim())) || null;
    }})()
    """
    browser.wait_until(f"Boolean(({btn_finder}))", f"action toast button ({action})", timeout_ms=timeout_ms)
    browser.real_click_element_js(btn_finder, what=f"action toast {action} button", after_ms=300)


def open_edit_alert_modal_from_trigger_selector(
    browser: OneWayCDPSession,
    trigger: str,
    *,
    is_js: bool = False,
    what: str = "missing-leg alert trigger",
) -> dict[str, Any]:
    """Trigger 1-click alert creation on a card, then click 'Change'/'שינוי' in the action toast to open the edit modal."""
    clear_m6_toasts(browser)
    if is_js:
        browser.wait_until(f"Boolean(({trigger}))", what, timeout_ms=10000)
        browser.real_click_element_js(trigger, what=what, after_ms=300)
    else:
        browser.wait_until(f"Boolean(document.querySelector({json.dumps(trigger)}))", what, timeout_ms=10000)
        browser.real_click(trigger, after_ms=300)
    wait_for_action_toast(browser, timeout_ms=8000)
    click_action_toast_button(browser, "change", timeout_ms=8000)
    browser.wait_until(
        f"Boolean(({_FIND_OPEN_ALERT_MODAL_JS}))",
        "compact missing-leg alert modal open and visible (edit mode)",
        timeout_ms=8000,
    )
    browser.pump(200)
    return inspect_compact_alert_modal(browser)


def open_missing_leg_alert_modal(
    browser: OneWayCDPSession,
    *,
    dest_iata: str,
    bonus_direction: Literal["inbound", "outbound"],
) -> dict[str, Any]:
    """Click the inline alert trigger (creating the 1-click alert), then click 'Change' in the toast to open the edit modal."""
    finder_js = find_missing_leg_alert_trigger_js(dest_iata, bonus_direction)
    return open_edit_alert_modal_from_trigger_selector(
        browser,
        finder_js,
        is_js=True,
        what=f"missing-leg alert trigger on {dest_iata} ({bonus_direction})",
    )


def inspect_compact_alert_modal(browser: OneWayCDPSession) -> dict[str, Any]:
    """Inspect the currently open compact missing-leg alert modal via semantic ARIA/input queries."""
    return browser.eval(
        f"""
        (() => {{
          const modal = ({_FIND_OPEN_ALERT_MODAL_JS});
          if (!modal) return {{ open: false }};
          const norm = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
          const isVis = (el) => {{
            if (!el) return false;
            const cs = getComputedStyle(el);
            if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          }};
          const r = modal.getBoundingClientRect();
          const vw = window.innerWidth, vh = window.innerHeight;
          const dateInputs = Array.from(modal.querySelectorAll('input[type="date"]')).map((inp) => ({{
            id: inp.id || '',
            name: inp.name || '',
            value: inp.value || '',
            min: inp.min || '',
            visible: isVis(inp),
          }}));
          const checkboxes = Array.from(modal.querySelectorAll('input[type="checkbox"]')).map((cb) => ({{
            id: cb.id || '',
            name: cb.name || '',
            checked: Boolean(cb.checked),
            visible: isVis(cb),
          }}));
          const selects = Array.from(modal.querySelectorAll('select')).map((s) => ({{
            id: s.id || '',
            name: s.name || '',
            value: s.value || '',
            visible: isVis(s),
          }}));
          const hiddenInputs = Array.from(modal.querySelectorAll('input[type="hidden"]')).map((h) => ({{
            id: h.id || '',
            name: h.name || '',
            value: h.value || '',
          }}));
          const interactive = Array.from(modal.querySelectorAll('button, input, select, a')).filter(isVis);
          const clipped = interactive
            .map((el) => {{
              const er = el.getBoundingClientRect();
              return {{
                tag: el.tagName.toLowerCase(),
                text: norm(el.innerText || el.getAttribute('aria-label') || el.name || el.id),
                outLeft: er.left < -1,
                outRight: er.right > vw + 1,
                outBottom: er.bottom > vh + 2,
              }};
            }})
            .filter((x) => x.outLeft || x.outRight);
          const hasOauthBtn = Boolean(modal.querySelector('#m6-btn-oauth-continue') && isVis(modal.querySelector('#m6-btn-oauth-continue')));
          return {{
            open: true,
            id: modal.id || '',
            text: norm(modal.innerText),
            rect: {{ x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom }},
            scrollW: modal.scrollWidth,
            clientW: modal.clientWidth,
            vw,
            vh,
            clipped,
            dateInputs,
            checkboxes,
            selects,
            hiddenInputs,
            hasOauthBtn,
            dataDirection: modal.getAttribute('data-match-direction') || modal.getAttribute('data-direction') || '',
            dataDestination: modal.getAttribute('data-destination-iata') || modal.getAttribute('data-dest') || '',
          }};
        }})()
        """
    )


def assert_smart_date_defaults(
    modal_info: dict[str, Any],
    *,
    existing_flight_date: str,
    missing_direction: Literal["OUTBOUND_ONLY", "INBOUND_ONLY"],
    min_allowed_date: Optional[str] = None,
    context: str = "",
) -> list[str]:
    """Assert prefilled visible ISO date inputs in compact alert modal respect smart direction-relative defaults."""
    prefix = f"[{context}] " if context else ""
    assert modal_info.get("open") is True, f"{prefix}Compact alert modal is not open"
    effective_min = min_allowed_date if min_allowed_date is not None else datetime.now(UTC).date().isoformat()
    vis_dates = [d["value"] for d in (modal_info.get("dateInputs") or []) if d.get("visible") and d.get("value")]
    assert len(vis_dates) >= 1, (
        f"{prefix}Expected at least 1 visible prefilled <input type='date'>, got {modal_info.get('dateInputs')}"
    )
    for dv in vis_dates:
        assert re.match(r"^\d{4}-\d{2}-\d{2}$", dv), f"{prefix}Invalid ISO date format: {dv!r}"
        try:
            date.fromisoformat(dv)
        except ValueError as exc:
            raise AssertionError(f"{prefix}Invalid calendar date {dv!r}: {exc}") from exc
        assert dv >= effective_min, f"{prefix}Smart default date {dv} < min_allowed_date {effective_min}"
    start_d = vis_dates[0]
    end_d = vis_dates[-1]
    assert start_d <= end_d, f"{prefix}Prefilled date range inverted: {start_d} > {end_d}"
    if missing_direction == "OUTBOUND_ONLY":
        assert end_d < existing_flight_date, (
            f"{prefix}Expected smart default dates for missing OUTBOUND strictly before return {existing_flight_date}, got {vis_dates}"
        )
    else:
        assert start_d > existing_flight_date, (
            f"{prefix}Expected smart default dates for missing INBOUND strictly after departure {existing_flight_date}, got {vis_dates}"
        )
    return vis_dates


def toggle_alert_modal_date_mode(
    browser: OneWayCDPSession,
    mode: Literal["single", "range"],
) -> dict[str, Any]:
    """Switch date mode (single date vs date range) inside the open compact alert modal and assert visible input count."""
    ow_mode_attr = "EXACT" if mode == "single" else "RANGE"
    pattern = (
        "(תאריך יחיד|תאריך מדויק|תאריך ספציפי|single date|exact date|specific date)"
        if mode == "single"
        else "(טווח|טווח תאריכים|range|date range)"
    )
    js_finder = f"""
    (() => {{
      const modal = ({_FIND_OPEN_ALERT_MODAL_JS});
      if (!modal) return null;
      const isVis = (el) => {{
        if (!el) return false;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }};
      const direct = modal.querySelector('[data-ow-date-mode="{ow_mode_attr}"], [data-date-mode="{mode}"], input[value="{mode}"]');
      if (direct && isVis(direct)) return direct;
      const rx = new RegExp({json.dumps(pattern)}, 'i');
      const candidates = Array.from(modal.querySelectorAll('button, label, [role="tab"], [role="radio"], input[type="radio"]')).filter(isVis);
      return candidates.find((el) => rx.test((el.innerText || el.getAttribute('aria-label') || '').trim())) || null;
    }})()
    """
    assert browser.eval(f"Boolean(({js_finder}))"), (
        f"Expected visible date-mode toggle control for mode={mode!r} inside compact alert modal"
    )
    browser.real_click_element_js(js_finder, what=f"alert modal date mode '{mode}'", after_ms=250)
    info = inspect_compact_alert_modal(browser)
    vis_count = sum(1 for d in (info.get("dateInputs") or []) if d.get("visible"))
    if mode == "single":
        assert vis_count == 1, (
            f"Expected exact 1 visible <input type='date'> in 'single' mode, got {vis_count}: {info.get('dateInputs')}"
        )
    else:
        assert vis_count >= 2, (
            f"Expected >= 2 visible <input type='date'> in 'range' mode, got {vis_count}: {info.get('dateInputs')}"
        )
    return info


def set_compact_alert_notify_email(browser: OneWayCDPSession, enabled: bool) -> dict[str, Any]:
    """Assert visible email-notification checkbox inside compact alert modal and toggle it to `enabled`."""
    cb_finder = f"""
    (() => {{
      const modal = ({_FIND_OPEN_ALERT_MODAL_JS});
      if (!modal) return null;
      const isVis = (el) => {{
        if (!el) return false;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }};
      const direct = modal.querySelector('#m6-ow-notify-email, input[type="checkbox"][name*="notify"], input[type="checkbox"][id*="notify"], input[type="checkbox"]');
      return (direct && isVis(direct)) ? direct : null;
    }})()
    """
    cur_state = browser.eval(
        f"(() => {{ const el = ({cb_finder}); return el ? {{ found: true, checked: Boolean(el.checked) }} : {{ found: false }}; }})()"
    )
    assert cur_state and cur_state.get("found") is True, (
        "Expected visible email-notification <input type='checkbox'> inside compact alert modal"
    )
    if bool(cur_state.get("checked")) != bool(enabled):
        browser.real_click_element_js(cb_finder, what=f"compact alert notify_email checkbox -> {enabled}", after_ms=200)
    after_state = browser.eval(
        f"(() => {{ const el = ({cb_finder}); return el ? {{ found: true, checked: Boolean(el.checked) }} : {{ found: false }}; }})()"
    )
    assert after_state and bool(after_state.get("checked")) == bool(enabled), (
        f"Expected compact alert notify_email checkbox checked={enabled}, got {after_state}"
    )
    return inspect_compact_alert_modal(browser)


def verify_guest_create_alert_pending_intent(
    browser: OneWayCDPSession,
    *,
    expected_dest: str,
    expected_direction: Literal["OUTBOUND_ONLY", "INBOUND_ONLY"],
) -> dict[str, Any]:
    """Click `#m6-btn-oauth-continue` on guest auth gate and verify CREATE_ALERT pending action persisted in storage."""
    assert browser.vis("#m6-btn-oauth-continue"), "Expected visible #m6-btn-oauth-continue on guest auth gate"
    browser.real_click("#m6-btn-oauth-continue", after_ms=400)
    browser.wait_until(
        """
        (() => {
          const scan = (st) => {
            if (!st) return false;
            for (let i = 0; i < st.length; i += 1) {
              const v = st.getItem(st.key(i)) || '';
              if (v.includes('CREATE_ALERT')) return true;
            }
            return false;
          };
          return scan(window.sessionStorage) || scan(window.localStorage);
        })()
        """,
        "CREATE_ALERT pending OAuth intent stored in sessionStorage/localStorage",
        timeout_ms=8000,
    )
    stored = browser.eval(
        """
        (() => {
          for (const st of [window.sessionStorage, window.localStorage]) {
            if (!st) continue;
            for (let i = 0; i < st.length; i += 1) {
              const k = st.key(i);
              const v = st.getItem(k) || '';
              if (v.includes('CREATE_ALERT')) {
                try { return { key: k, parsed: JSON.parse(v) }; } catch (_) { return { key: k, raw: v }; }
              }
            }
          }
          return null;
        })()
        """
    )
    assert stored is not None, "Pending CREATE_ALERT intent missing from sessionStorage/localStorage"
    parsed = stored.get("parsed") or {}
    pending = parsed.get("pending_action") or parsed
    assert pending.get("type") == "CREATE_ALERT", f"Expected pending_action.type=='CREATE_ALERT', got {stored}"
    payload = pending.get("payload") or {}
    assert payload.get("match_direction") == expected_direction, (
        f"Expected pending CREATE_ALERT match_direction={expected_direction!r}, got {payload}"
    )
    dests = [str(x).upper() for x in (payload.get("destination_iatas") or [])]
    assert expected_dest.upper() in dests or (expected_dest.upper() == "FCO" and "ROM" in dests), (
        f"Expected {expected_dest!r} in pending CREATE_ALERT destination_iatas, got {payload}"
    )
    return parsed


def set_compact_alert_dates(
    browser: OneWayCDPSession,
    start_date: str,
    end_date: Optional[str] = None,
) -> None:
    """Set visible `<input type='date'>` values inside the open compact alert modal and fire input/change."""
    browser.eval(
        f"""
        (() => {{
          const modal = ({_FIND_OPEN_ALERT_MODAL_JS});
          if (!modal) return false;
          const isVis = (el) => {{
            const cs = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
          }};
          const inputs = Array.from(modal.querySelectorAll('input[type="date"]')).filter(isVis);
          const allInputs = inputs.length ? inputs : Array.from(modal.querySelectorAll('input[type="date"]'));
          const setVal = (inp, val) => {{
            if (!inp) return;
            inp.value = val;
            inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
            inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
          }};
          if (allInputs.length >= 1) setVal(allInputs[0], {json.dumps(start_date)});
          if (allInputs.length >= 2 && {json.dumps(end_date)} !== null) setVal(allInputs[1], {json.dumps(end_date)});
          return true;
        }})()
        """
    )
    browser.pump(150)


def submit_compact_alert_modal(browser: OneWayCDPSession, *, wait_close: bool = True) -> None:
    """Click the primary submit button inside the open compact alert modal."""
    submit_finder = f"""
    (() => {{
      const modal = ({_FIND_OPEN_ALERT_MODAL_JS});
      if (!modal) return null;
      const isVis = (el) => {{
        const cs = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0;
      }};
      const primary = modal.querySelector('button[type="submit"], .m6-btn-primary');
      if (primary && isVis(primary)) return primary;
      const btns = Array.from(modal.querySelectorAll('button')).filter(isVis);
      return btns.find((b) => /(שמירת|שמור|עדכן|צור|התראה|הפעל|save|update|create|set alert)/i.test(b.innerText || '')) || null;
    }})()
    """
    browser.wait_until(f"Boolean(({submit_finder}))", "compact alert modal submit button", timeout_ms=6000)
    browser.real_click_element_js(submit_finder, what="compact alert modal submit", after_ms=400)
    if wait_close:
        browser.wait_until(
            f"!Boolean(({_FIND_OPEN_ALERT_MODAL_JS}))",
            "compact alert modal closed after submit",
            timeout_ms=10000,
        )
        browser.pump(250)


def trigger_guest_alert_auth_gate(
    browser: OneWayCDPSession,
    *,
    dest_iata: str,
    bonus_direction: Literal["inbound", "outbound"],
) -> None:
    """Click the missing-leg alert trigger as an unauthenticated guest and verify immediate OAuth value sheet (zero form/toast)."""
    clear_m6_toasts(browser)
    finder_js = find_missing_leg_alert_trigger_js(dest_iata, bonus_direction)
    browser.wait_until(f"Boolean(({finder_js}))", f"guest missing-leg alert trigger on {dest_iata} ({bonus_direction})", timeout_ms=10000)
    browser.real_click_element_js(finder_js, what=f"guest missing-leg alert trigger ({dest_iata})", after_ms=300)
    browser.wait_until(
        "Boolean(document.querySelector('#m6-overlay-root .m6-modal #m6-btn-oauth-continue') && window.__fvpTest.vis('#m6-btn-oauth-continue'))",
        "guest contextual OAuth login gate (#m6-btn-oauth-continue)",
        timeout_ms=8000,
    )
    gate_check = browser.eval(
        f"""
        (() => ({{
          hasOneWayModal: Boolean(document.querySelector('#m6-oneway-alert-modal')),
          hasActionToast: Boolean(({_FIND_ACTION_TOAST_JS})),
        }}))()
        """
    )
    assert gate_check["hasOneWayModal"] is False, f"Guest click must skip #m6-oneway-alert-modal: {gate_check}"
    assert gate_check["hasActionToast"] is False, f"Guest click must not render signed-in action toast: {gate_check}"
    browser.pump(200)


def open_share_modal_for_card(browser: OneWayCDPSession, card_selector: str) -> None:
    """Open `#share-plan-modal` for a given proposal card (handling direct trigger or card `⋯` menu)."""
    direct_sel = f"{card_selector} .btn-share-plan[data-share-plan-trigger='true']"
    if browser.vis(direct_sel):
        browser.real_click(direct_sel, after_ms=350)
    else:
        click_card_more_item(browser, ".btn-share-plan[data-share-plan-trigger='true']", card_selector=card_selector)
    browser.wait_until(
        "Boolean(document.querySelector('#share-plan-modal.is-open, #share-plan-modal') && window.__fvpTest.vis('#share-plan-modal'))",
        "#share-plan-modal open and visible",
        timeout_ms=8000,
    )
    browser.pump(200)


def install_share_pdf_and_whatsapp_spies(browser: OneWayCDPSession) -> None:
    """Install non-invasive browser spies for WhatsApp `window.open` and PDF `URL.createObjectURL` / `<a download>`."""
    browser.eval(
        """
        (() => {
          window.__owCapturedOpen = [];
          window.__owCapturedPdfBlobs = [];
          window.__owCapturedDownloads = [];
          window.open = (u) => {
            window.__owCapturedOpen.push(String(u || ''));
            return null;
          };
          if (!window.__owOrigCreateObjectURL && window.URL && typeof window.URL.createObjectURL === 'function') {
            window.__owOrigCreateObjectURL = window.URL.createObjectURL.bind(window.URL);
            window.URL.createObjectURL = (blob) => {
              try {
                if (blob && typeof blob.size === 'number') {
                  window.__owCapturedPdfBlobs.push({
                    size: Number(blob.size || 0),
                    type: String(blob.type || ''),
                  });
                }
              } catch (_) {}
              return window.__owOrigCreateObjectURL(blob);
            };
          }
          if (!window.__owOrigAnchorClick) {
            window.__owOrigAnchorClick = HTMLAnchorElement.prototype.click;
            HTMLAnchorElement.prototype.click = function () {
              const dl = String(this.getAttribute('download') || this.download || '');
              if (dl) {
                window.__owCapturedDownloads.push({
                  download: dl,
                  href: String(this.getAttribute('href') || ''),
                });
                if (/\\.pdf$/i.test(dl)) return;
              }
              return window.__owOrigAnchorClick.apply(this, arguments);
            };
          }
          return true;
        })()
        """
    )


def assert_share_modal_pdf_download_works(browser: OneWayCDPSession, *, context: str = "") -> dict[str, Any]:
    """Assert `#btn-share-download-pdf` is visible, generates a non-empty PDF Blob, and triggers a `.pdf` download."""
    prefix = f"[{context}] " if context else ""
    assert browser.vis("#btn-share-download-pdf"), f"{prefix}Expected #btn-share-download-pdf visible inside share modal"
    before_blobs = int(browser.eval("(window.__owCapturedPdfBlobs || []).length") or 0)
    browser.real_click("#btn-share-download-pdf", after_ms=400)
    browser.wait_until(
        f"(window.__owCapturedPdfBlobs || []).length > {before_blobs}",
        f"{prefix}PDF Blob created by #btn-share-download-pdf",
        timeout_ms=10000,
    )
    res = browser.eval(
        """
        (() => ({
          blobs: window.__owCapturedPdfBlobs || [],
          downloads: window.__owCapturedDownloads || [],
          modalText: document.querySelector('#share-plan-modal')?.innerText || '',
        }))()
        """
    )
    new_blobs = (res.get("blobs") or [])[before_blobs:]
    assert new_blobs, f"{prefix}Expected non-empty PDF blob capture, got {res}"
    last_blob = new_blobs[-1]
    assert int(last_blob.get("size") or 0) > 1000, f"{prefix}Generated PDF blob suspiciously small: {last_blob}"
    assert "pdf" in str(last_blob.get("type") or "").lower() or any(
        str(d.get("download") or "").lower().endswith(".pdf") for d in (res.get("downloads") or [])
    ), f"{prefix}Expected application/pdf blob or .pdf download filename, got {res}"
    return res


def assert_hunter_workspace_supports_inbound_only(browser: OneWayCDPSession, *, context: str = "") -> str:
    """Verify Alerts workspace (`/?view=hunter`) exposes `INBOUND_ONLY` direction control in `#m6-hunt-form`."""
    prefix = f"[{context}] " if context else ""
    initial = browser.eval(
        """
        (() => {
          const ws = document.querySelector('#m6-dedicated-view');
          if (!ws) return { found: false };
          const form = ws.querySelector('#m6-hunt-form');
          const toggleBtn = ws.querySelector('#m6-btn-toggle-new-hunt');
          return {
            found: true,
            hasForm: Boolean(form && window.__fvpTest && window.__fvpTest.vis(form)),
            hasToggleBtn: Boolean(toggleBtn && window.__fvpTest && window.__fvpTest.vis(toggleBtn)),
            wsText: (ws.innerText || '').trim(),
          };
        })()
        """
    )
    assert initial and initial.get("found"), f"{prefix}#m6-dedicated-view not found"
    saved_ws_txt = str(initial.get("wsText") or "")
    for bad in ("טיסה רגילה", "LY_CASH"):
        assert bad not in saved_ws_txt, f"{prefix}Forbidden {bad!r} in Alerts workspace: {saved_ws_txt!r}"

    if not initial.get("hasForm"):
        assert initial.get("hasToggleBtn"), (
            f"{prefix}Expected #m6-hunt-form or visible #m6-btn-toggle-new-hunt inside Alerts workspace"
        )
        browser.real_click("#m6-btn-toggle-new-hunt", after_ms=300)
        browser.wait_until(
            "window.__fvpTest.vis('#m6-hunt-form')",
            f"{prefix}#m6-hunt-form visible after clicking #m6-btn-toggle-new-hunt",
            timeout_ms=8000,
        )

    info = browser.eval(
        """
        (() => {
          const ws = document.querySelector('#m6-dedicated-view');
          if (!ws) return { found: false };
          const form = ws.querySelector('#m6-hunt-form');
          const dirEl = form
            ? form.querySelector('[data-hunt-dir="INBOUND_ONLY"], option[value="INBOUND_ONLY"], input[value="INBOUND_ONLY"]')
            : null;
          return {
            found: true,
            hasForm: Boolean(form && window.__fvpTest && window.__fvpTest.vis(form)),
            hasInboundOption: Boolean(dirEl),
            inboundOptionText: dirEl ? (dirEl.innerText || dirEl.textContent || '').trim() : '',
            wsText: (ws.innerText || '').trim(),
          };
        })()
        """
    )
    assert info and info.get("found"), f"{prefix}#m6-dedicated-view not found"
    assert info.get("hasForm"), f"{prefix}Expected #m6-hunt-form inside Alerts workspace"
    assert info.get("hasInboundOption"), f"{prefix}Expected INBOUND_ONLY direction option in #m6-hunt-form, got {info}"
    expanded_ws_txt = str(info.get("wsText") or "")
    for bad in ("טיסה רגילה", "LY_CASH"):
        assert bad not in expanded_ws_txt, f"{prefix}Forbidden {bad!r} in Alerts workspace: {expanded_ws_txt!r}"
    return saved_ws_txt or expanded_ws_txt

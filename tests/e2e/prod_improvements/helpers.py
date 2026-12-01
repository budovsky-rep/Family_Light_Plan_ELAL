"""Shared opaque-box helpers for `tests/e2e/prod_improvements/` (R1–R5).

Reuses `tests.e2e.m7_upgrade.harness` strictly READ-ONLY without modifying any file
under `tests/e2e/m7_upgrade/`. Provides deterministic SQLite seeding for isolated
temporary DBs, 6-tuple deduplication key extraction, recursive 27-key admin leakage
assertions, and local Chrome CDP wrappers over `browser.call(...)` / `browser.eval(...)`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Optional
import urllib.error
import urllib.request

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_DEP_2,
    CLEAN_RET,
    CLEAN_RET_2,
    ChromeCDPSession,
    EnvGuard,
    M7TestEnv,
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

__all__ = [
    "ADMIN_DIAGNOSTIC_KEYS",
    "CLEAN_DEP",
    "CLEAN_DEP_2",
    "CLEAN_RET",
    "CLEAN_RET_2",
    "DEC_DEP",
    "DEC_RET",
    "JAN_DEP",
    "JAN_RET",
    "SCREENSHOT_STEMS",
    "ChromeCDPSession",
    "EnvGuard",
    "M7TestEnv",
    "alert_status",
    "assert_booking_modal_geometry",
    "assert_calendar_geometry",
    "assert_desktop_left_aligned",
    "assert_desktop_zone_nav_left_aligned",
    "assert_freshness_contract",
    "assert_no_admin_leakage",
    "assert_no_usd_fields_in_alt_strategy",
    "cdp_enable_clipboard",
    "cdp_enable_touch",
    "cdp_hover_selector",
    "cdp_move_mouse",
    "cdp_press_space",
    "cdp_settle_and_assert_clean",
    "click_card_more_item",
    "find_proposal_by_dest",
    "has_zero_of_100",
    "http_get_text",
    "is_matched_status",
    "open_booking_modal",
    "open_desktop_menu",
    "open_favorites_view",
    "open_hunter_view",
    "open_mobile_more_sheet",
    "open_search_filters_drawer",
    "proposal_dedup_key",
    "proposal_requires_verify",
    "proposal_strategy",
    "run_specific_search_in_browser",
    "seed_uncatalogued_roundtrip",
    "set_bonus_inventory_timestamps",
    "sync_dest_roundtrip",
    "toggle_calendar_via_ui",
    "toggle_locale_via_ui",
    "unwrap_alert",
    "unwrap_favorite",
    "wait_spa_boot",
]

# Extra canonical EL AL flight numbers for destinations not in `harness._CANONICAL_FLIGHTS`
# so multi-destination syncs (e.g. DXB + FCO + WAW) never collide on default `LY381`.
_EXTRA_FLIGHTS: dict[str, dict[str, tuple[str, str, str]]] = {
    "DXB": {"OUTBOUND": ("LY973", "09:10", "14:25"), "INBOUND": ("LY974", "16:15", "18:35")},
    "WAW": {"OUTBOUND": ("LY563", "07:05", "10:05"), "INBOUND": ("LY564", "11:25", "16:10")},
    "SZG": {"OUTBOUND": ("LY5151", "07:30", "10:35"), "INBOUND": ("LY5152", "12:00", "16:40")},
    "LCA": {"OUTBOUND": ("LY2431", "08:20", "09:20"), "INBOUND": ("LY2432", "10:40", "11:40")},
}

UTC = timezone.utc

# Deterministic 2027/2026 seasonal windows verified against catalog WSS:
# Jan: DXB (ANY=100, SKI=0) > FCO (ANY=81.9) > WAW (ANY=41.2); ZRH (SKI=82.8)
JAN_DEP = "2027-01-11"
JAN_RET = "2027-01-18"
# Dec: VIE (FEST=88.3) vs DXB (FEST=0.0)
DEC_DEP = "2026-12-06"
DEC_RET = "2026-12-13"

# All 27 admin diagnostic keys from `SQLiteRepository.get_bonus_sync_diagnostics()`
# plus the `admin_bonus_sync` envelope key — MUST NEVER leak to non-admin endpoints.
ADMIN_DIAGNOSTIC_KEYS: frozenset[str] = frozenset(
    {
        "admin_bonus_sync",
        "checked_at_utc",
        "as_of_utc",
        "inventory_source",
        "sync_source",
        "sync_mode",
        "horizon_days",
        "horizon_start_date",
        "horizon_end_date",
        "overall_status",
        "health_state",
        "last_synced_at",
        "last_synced_at_utc",
        "oldest_synced_at_utc",
        "age_hours",
        "last_sync_age_hours",
        "total_rows",
        "total_active_rows",
        "destinations_count",
        "active_destinations_count",
        "min_flight_date",
        "max_flight_date",
        "period_count",
        "total_periods_count",
        "covered_periods_count",
        "partial_periods_count",
        "empty_periods_count",
        "periods",
    }
)

SCREENSHOT_STEMS: tuple[str, ...] = (
    "01_desktop_search_dedup_fresh",
    "02_desktop_stale_warning",
    "03_desktop_booking_modal_copied",
    "04_desktop_ctos_tooltip",
    "05_mobile_ctos_tooltip",
    "06_desktop_climate_mismatch_and_missing",
    "07_desktop_calendar_left_aligned",
    "08_desktop_favorites_back_to_search",
    "09_desktop_hunter_back_to_search",
    "10_mobile_booking_modal_and_nav",
    "11_desktop_account_dropdown_menu",
)

_FIND_FAVORITES_NAV_JS = r"""
(() => {
  const byId = document.querySelector('#btn-open-favorites, #btn-nav-favorites, #btn-open-dossier, #btn-mobile-dock-saved');
  if (byId && window.__fvpTest.vis(byId)) return byId;
  const btns = Array.from(document.querySelectorAll('#app-header button, #app-header a, #mobile-thumb-dock button'))
    .filter((el) => !el.matches('#btn-header-auth, #btn-header-account, #btn-header-signout, #header-brand'));
  return btns.find((el) => window.__fvpTest.vis(el) && /(מועדפים|שמורים|Favorites|Shortlist)/i.test(el.textContent || '')) || null;
})()
"""

_FIND_HUNTER_NAV_JS = r"""
(() => {
  const byId = document.querySelector('#btn-open-hunter, #btn-nav-hunter, #btn-open-alerts, #btn-open-dossier');
  if (byId && window.__fvpTest.vis(byId)) return byId;
  const btns = Array.from(document.querySelectorAll('#app-header button, #app-header a, #mobile-thumb-dock button'))
    .filter((el) => !el.matches('#btn-header-auth, #btn-header-account, #btn-header-signout, #header-brand'));
  return btns.find((el) => window.__fvpTest.vis(el) && /(צייד|התראות|Hunter|Alerts)/i.test(el.textContent || '')) || null;
})()
"""

_FIND_WORKSPACE_JS = r"""
(() => {
  const candidates = [
    document.querySelector('#m6-dedicated-view'),
    document.querySelector('[data-m6-view="favorites"]'),
    document.querySelector('[data-m6-view="hunter"]'),
    document.querySelector('.m6-dedicated-view'),
  ].filter(Boolean);
  return candidates.find((el) => window.__fvpTest.vis(el)) || null;
})()
"""


# ---------------------------------------------------------------------------
# Deterministic SQLite Seeding & Sync Helpers (isolated `env.db_path` ONLY)
# ---------------------------------------------------------------------------
def sync_dest_roundtrip(
    env: M7TestEnv,
    dest: str,
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    *,
    out_econ: int | str = 2,
    in_econ: int | str = 2,
    out_prem: int | str = 0,
    in_prem: int | str = 0,
    out_biz: int | str = 0,
    in_biz: int | str = 0,
    reconcile_first: bool = True,
    client: Any = None,
) -> Any:
    """Sync a deterministic roundtrip with collision-free flight numbers for all catalog destinations."""
    dest_u = dest.upper()
    extra = _EXTRA_FLIGHTS.get(dest_u)
    if extra is None:
        return env.sync_roundtrip(
            dest_u,
            dep_date,
            ret_date,
            out_econ=out_econ,
            in_econ=in_econ,
            out_prem=out_prem,
            in_prem=in_prem,
            out_biz=out_biz,
            in_biz=in_biz,
            reconcile_first=reconcile_first,
            client=client,
        )
    out_fn, out_dep_t, out_arr_t = extra["OUTBOUND"]
    in_fn, in_dep_t, in_arr_t = extra["INBOUND"]
    reconcile_slices = (
        [{"destinations": [dest_u], "start_date": dep_date, "end_date": ret_date, "cabins": ["E", "A", "I"]}]
        if reconcile_first
        else None
    )
    flights = [
        env.flight_row(
            dest_u,
            dep_date,
            "OUTBOUND",
            flight_number=out_fn,
            dep_time=out_dep_t,
            arr_time=out_arr_t,
            economy_seats=out_econ,
            premium_seats=out_prem,
            business_seats=out_biz,
        ),
        env.flight_row(
            dest_u,
            ret_date,
            "INBOUND",
            flight_number=in_fn,
            dep_time=in_dep_t,
            arr_time=in_arr_t,
            economy_seats=in_econ,
            premium_seats=in_prem,
            business_seats=in_biz,
        ),
    ]
    return env.sync_flights(
        flights,
        destinations=[dest_u],
        start_date=dep_date,
        end_date=ret_date,
        reconcile_slices=reconcile_slices,
        client=client,
    )


def proposal_strategy(proposal: dict[str, Any]) -> str:
    """Read `fulfillment_strategy` from `proposal['itinerary']` (with top-level fallback)."""
    itin = proposal.get("itinerary") or {}
    return str(itin.get("fulfillment_strategy") or proposal.get("fulfillment_strategy") or "")


def proposal_requires_verify(proposal: dict[str, Any]) -> bool:
    """Read `requires_two_plus_seat_verification` from `proposal['itinerary']` (with top-level fallback)."""
    itin = proposal.get("itinerary") or {}
    if "requires_two_plus_seat_verification" in itin:
        return bool(itin["requires_two_plus_seat_verification"])
    return bool(proposal.get("requires_two_plus_seat_verification", False))


def set_bonus_inventory_timestamps(
    db_path: Path,
    *,
    age_hours: float,
    expires_in_hours: float = 168.0,
) -> str:
    """Set `fetched_at` and `expires_at` on all rows in isolated `elal_bonus_availability`."""
    now = datetime.now(UTC).replace(microsecond=0)
    fetched_iso = (now - timedelta(hours=age_hours)).isoformat().replace("+00:00", "Z")
    expires_iso = (now + timedelta(hours=expires_in_hours)).isoformat().replace("+00:00", "Z")
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "UPDATE elal_bonus_availability SET fetched_at = ?, expires_at = ?",
            (fetched_iso, expires_iso),
        )
        assert cur.rowcount >= 1, (
            f"set_bonus_inventory_timestamps updated 0 rows in {db_path}; seed inventory first"
        )
        conn.commit()
    finally:
        conn.close()
    return fetched_iso


def seed_uncatalogued_roundtrip(
    db_path: Path,
    dest: str = "ZZZ",
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    *,
    age_hours: float = 1.0,
    expires_in_hours: float = 168.0,
    out_econ: int = 2,
    in_econ: int = 2,
) -> None:
    """Directly INSERT an uncatalogued destination (e.g. 'ZZZ') into `elal_bonus_availability`.

    NOTE: `POST /api/v1/elal-bonus/sync` silently skips IATAs not in `DESTINATION_CATALOG`,
    so direct SQLite insertion into the isolated test DB is required for `MISSING_DATA`.
    """
    dest_u = dest.upper()
    now = datetime.now(UTC).replace(microsecond=0)
    f_iso = (now - timedelta(hours=age_hours)).isoformat().replace("+00:00", "Z")
    e_iso = (now + timedelta(hours=expires_in_hours)).isoformat().replace("+00:00", "Z")
    out_two_plus = 1 if out_econ >= 2 else 0
    in_two_plus = 1 if in_econ >= 2 else 0
    rows = [
        (
            f"LY991_{dest_u}_{dep_date}",
            "TLV",
            dest_u,
            "OUTBOUND",
            "LY991",
            "LY",
            dep_date,
            "08:00",
            "11:00",
            out_econ,
            out_two_plus,
            "E",
            0,
            0,
            "P",
            0,
            0,
            "I",
            "ZONE_B",
            15000,
            30000,
            45000,
            0,
            45.0,
            "https://www.elal.com/rbddataclients/#live",
            f_iso,
            e_iso,
        ),
        (
            f"LY992_{dest_u}_{ret_date}",
            dest_u,
            "TLV",
            "INBOUND",
            "LY992",
            "LY",
            ret_date,
            "14:00",
            "17:00",
            in_econ,
            in_two_plus,
            "E",
            0,
            0,
            "P",
            0,
            0,
            "I",
            "ZONE_B",
            15000,
            30000,
            45000,
            0,
            45.0,
            "https://www.elal.com/rbddataclients/#live",
            f_iso,
            e_iso,
        ),
    ]
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executemany(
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
            rows,
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# API Contract & Assertion Helpers
# ---------------------------------------------------------------------------
def _extract_leg_flight_numbers(itin: dict[str, Any], side: str) -> tuple[str, ...]:
    direct = itin.get(f"{side}_flight_numbers")
    if isinstance(direct, (list, tuple)) and direct:
        return tuple(str(x).strip().upper() for x in direct if str(x).strip())
    legs = itin.get(f"{side}_legs") or []
    nums = [
        str(leg.get("flight_number") or "").strip().upper()
        for leg in legs
        if isinstance(leg, dict) and str(leg.get("flight_number") or "").strip()
    ]
    return tuple(nums)


def proposal_dedup_key(
    proposal: dict[str, Any],
) -> tuple[str, str, str, str, tuple[str, ...], tuple[str, ...]]:
    """Extract the exact 6-tuple deduplication key per `PROJECT.md § 1`."""
    itin = proposal.get("itinerary") or {}
    dest = str(itin.get("destination_iata") or "").strip().upper()
    ret_orig = str(itin.get("return_origin_iata") or dest).strip().upper()
    dep = str(itin.get("departure_date") or "").strip()
    ret = str(itin.get("return_date") or "").strip()
    out_nums = _extract_leg_flight_numbers(itin, "outbound")
    in_nums = _extract_leg_flight_numbers(itin, "inbound")
    return (dest, ret_orig, dep, ret, out_nums, in_nums)


def assert_no_admin_leakage(payload: Any, context: str = "") -> None:
    """Recursively verify that none of the 27+ admin diagnostic keys appear in `payload`."""
    leaked: list[str] = []

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                k_str = str(k)
                here = f"{path}.{k_str}" if path else k_str
                if k_str in ADMIN_DIAGNOSTIC_KEYS:
                    leaked.append(here)
                _walk(v, here)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(payload, "")
    assert not leaked, f"[{context}] Admin diagnostic keys leaked in public payload: {leaked}"


def assert_no_usd_fields_in_alt_strategy(alt: dict[str, Any], context: str = "") -> None:
    """Assert that an `alternative_strategies` item contains zero USD/cash/price fields or text."""
    forbidden_tokens = ("usd", "price", "cost_usd", "cash_usd", "cents", "amount_usd", "fare_usd", "$")
    for k, v in alt.items():
        kl = str(k).lower()
        for tok in ("usd", "price", "cents", "fare", "cost"):
            assert tok not in kl, f"[{context}] Forbidden currency/price key {k!r} in alternative_strategy: {alt}"
        if isinstance(v, str):
            vl = v.lower()
            for tok in forbidden_tokens:
                assert tok not in vl, (
                    f"[{context}] Forbidden currency/price token {tok!r} in {k}={v!r}: {alt}"
                )


def assert_freshness_contract(
    data: dict[str, Any],
    *,
    expect_stale: bool,
    expect_synced_at_non_empty: bool = True,
    context: str = "",
) -> None:
    """Verify public `inventory_last_synced_at` and `is_inventory_stale` contract (`PROJECT.md § 2`)."""
    assert "inventory_last_synced_at" in data, (
        f"[{context}] Missing 'inventory_last_synced_at' in response keys={sorted(data.keys())}"
    )
    assert "is_inventory_stale" in data, (
        f"[{context}] Missing 'is_inventory_stale' in response keys={sorted(data.keys())}"
    )
    assert isinstance(data["is_inventory_stale"], bool), (
        f"[{context}] 'is_inventory_stale' must be bool, got {data['is_inventory_stale']!r}"
    )
    assert data["is_inventory_stale"] is expect_stale, (
        f"[{context}] Expected is_inventory_stale={expect_stale}, got {data['is_inventory_stale']!r} "
        f"(inventory_last_synced_at={data.get('inventory_last_synced_at')!r})"
    )
    synced_at = data["inventory_last_synced_at"]
    if expect_synced_at_non_empty:
        assert isinstance(synced_at, str) and len(synced_at) >= 19, (
            f"[{context}] Expected ISO-8601 inventory_last_synced_at, got {synced_at!r}"
        )
        # Validate parseable ISO-8601 UTC timestamp
        datetime.fromisoformat(synced_at.replace("Z", "+00:00"))
    else:
        assert synced_at is None, (
            f"[{context}] Expected inventory_last_synced_at=None for empty DB, got {synced_at!r}"
        )


def find_proposal_by_dest(
    proposals: list[dict[str, Any]],
    dest_iata: str,
    ret_origin_iata: Optional[str] = None,
) -> dict[str, Any]:
    dest_u = dest_iata.upper()
    ret_u = (ret_origin_iata or dest_u).upper()
    for p in proposals:
        itin = p.get("itinerary") or {}
        d = str(itin.get("destination_iata") or "").upper()
        r = str(itin.get("return_origin_iata") or d).upper()
        if d == dest_u and r == ret_u:
            return p
    found = [
        (
            (p.get("itinerary") or {}).get("destination_iata"),
            (p.get("itinerary") or {}).get("return_origin_iata"),
        )
        for p in proposals
    ]
    raise AssertionError(f"Proposal for ({dest_u}->{ret_u}) not found in proposals={found}")


def http_get_text(base_url: str, path: str) -> tuple[int, str]:
    """Perform a direct HTTP GET against the live server and return `(status_code, body_text)`."""
    req = urllib.request.Request(f"{base_url}{path}", method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Local Chrome CDP Wrappers (NO edits to `tests/e2e/m7_upgrade/harness.py`)
# ---------------------------------------------------------------------------
def cdp_enable_clipboard(browser: ChromeCDPSession, base_url: str) -> None:
    """Focus window & grant clipboard permissions so real `navigator.clipboard.readText()` works."""
    browser.call("Page.bringToFront")
    browser.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
    browser.call(
        "Browser.grantPermissions",
        {
            "origin": base_url,
            "permissions": ["clipboardReadWrite", "clipboardSanitizedWrite"],
        },
    )


def cdp_press_space(browser: ChromeCDPSession, after_ms: int = 200) -> None:
    """Dispatch real keyboard Space (`vk=32`) via CDP `Input.dispatchKeyEvent`."""
    payload = {
        "key": " ",
        "code": "Space",
        "windowsVirtualKeyCode": 32,
        "nativeVirtualKeyCode": 32,
        "text": " ",
    }
    browser.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", **payload})
    browser.call("Input.dispatchKeyEvent", {"type": "keyUp", **payload})
    browser.pump(after_ms)


def cdp_move_mouse(browser: ChromeCDPSession, x: float, y: float, after_ms: int = 180) -> None:
    """Move mouse pointer via CDP `Input.dispatchMouseEvent`."""
    browser.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": float(x), "y": float(y)})
    browser.pump(after_ms)


def cdp_hover_selector(browser: ChromeCDPSession, selector: str, after_ms: int = 220) -> None:
    """Scroll `selector` into view and hover mouse at its center via CDP."""
    pt = browser.eval(
        f"""
        (() => {{
          const el = document.querySelector({json.dumps(selector)});
          if (!el) return null;
          el.scrollIntoView({{block: 'center', inline: 'center'}});
          const r = el.getBoundingClientRect();
          return {{x: r.left + r.width / 2, y: r.top + r.height / 2}};
        }})()
        """
    )
    assert pt is not None, f"Element not found for hover: {selector}"
    cdp_move_mouse(browser, pt["x"], pt["y"], after_ms=after_ms)


def cdp_enable_touch(browser: ChromeCDPSession, enabled: bool = True, max_touch_points: int = 5) -> None:
    """Toggle CDP touch emulation for mobile interaction tests."""
    browser.call(
        "Emulation.setTouchEmulationEnabled",
        {"enabled": bool(enabled), "maxTouchPoints": int(max_touch_points)},
    )


def cdp_settle_and_assert_clean(
    browser: ChromeCDPSession,
    *,
    expected_dir: str = "rtl",
    expected_lang: Optional[str] = None,
    context: str = "",
) -> None:
    """Wait for fonts + 2x rAF + pump(250), then assert 0 JS errors, 0 horizontal overflow, and dir."""
    browser.eval(
        """
        (async () => {
          if (document.fonts && document.fonts.ready) await document.fonts.ready;
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          return true;
        })()
        """
    )
    browser.pump(250)
    errs = browser.js_errors()
    assert errs == [], f"[{context}] Browser JS/console errors detected: {errs}"
    metrics = browser.eval(
        """
        ({
          scrollW: document.documentElement.scrollWidth,
          innerW: window.innerWidth,
          dir: document.documentElement.dir,
          lang: document.documentElement.lang,
        })
        """
    )
    assert metrics["scrollW"] <= metrics["innerW"] + 1, (
        f"[{context}] Horizontal overflow detected: scrollWidth={metrics['scrollW']} > innerWidth={metrics['innerW']}"
    )
    assert metrics["dir"] == expected_dir, (
        f"[{context}] Expected document.documentElement.dir={expected_dir!r}, got {metrics['dir']!r}"
    )
    if expected_lang is not None:
        assert metrics["lang"] == expected_lang, (
            f"[{context}] Expected document.documentElement.lang={expected_lang!r}, got {metrics['lang']!r}"
        )


# ---------------------------------------------------------------------------
# Reusable SPA Browser Workflow Helpers
# ---------------------------------------------------------------------------
def wait_spa_boot(browser: ChromeCDPSession, expected_email: Optional[str] = None) -> None:
    """Wait until the SPA shell finishes booting (and optional user email appears in header)."""
    browser.wait_until(
        "Boolean(document.querySelector('#proposals-container') && document.querySelector('#app-header'))",
        "SPA root header and proposals container",
        timeout_ms=15000,
    )
    if expected_email:
        browser.wait_until(
            f"(() => {{ const el = document.querySelector('#header-account-email, #auth-user-email'); "
            f"return Boolean(el && (el.textContent || '').includes({json.dumps(expected_email)})); }})()",
            f"authenticated user {expected_email} in header",
            timeout_ms=12000,
        )
    browser.pump(350)


def run_specific_search_in_browser(
    browser: ChromeCDPSession,
    *,
    dep_date: str = CLEAN_DEP,
    ret_date: str = CLEAN_RET,
    dest_value: Optional[str] = "ROM",
    flex_days: str = "0",
    wait_for_cards: bool = True,
) -> None:
    """Run a SPECIFIC_DATES search in the live SPA using real inputs and `#btn-run-search`."""
    if browser.vis("#tab-mode-specific"):
        browser.real_click("#tab-mode-specific", after_ms=200)
    else:
        browser.eval("document.querySelector('#tab-mode-specific')?.click(); true")
        browser.pump(180)
    browser.eval(
        f"""
        (() => {{
          const dep = document.querySelector('#input-dep-date');
          const ret = document.querySelector('#input-ret-date');
          const flex = document.querySelector('#input-flex-days');
          const sel = document.querySelector('#select-destination');
          if (dep) {{
            dep.value = {json.dumps(dep_date)};
            dep.dispatchEvent(new Event('input', {{bubbles: true}}));
            dep.dispatchEvent(new Event('change', {{bubbles: true}}));
          }}
          if (ret) {{
            ret.value = {json.dumps(ret_date)};
            ret.dispatchEvent(new Event('input', {{bubbles: true}}));
            ret.dispatchEvent(new Event('change', {{bubbles: true}}));
          }}
          if (flex) {{
            flex.value = {json.dumps(flex_days)};
            flex.dispatchEvent(new Event('change', {{bubbles: true}}));
          }}
          if (sel) {{
            const wanted = {json.dumps(dest_value)};
            if (wanted === null) {{
              const anyOpt = Array.from(sel.options).find((o) => o.value === 'ANYWHERE' || o.value === '');
              Array.from(sel.options).forEach((o) => {{ o.selected = Boolean(anyOpt && o === anyOpt); }});
              sel.value = anyOpt ? anyOpt.value : 'ANYWHERE';
            }} else {{
              const opt = Array.from(sel.options).find((o) => o.value === wanted || (wanted === 'ROM' && o.value === 'FCO'));
              if (opt) {{
                Array.from(sel.options).forEach((o) => {{ o.selected = (o === opt); }});
                sel.value = opt.value;
              }}
            }}
            sel.dispatchEvent(new Event('change', {{bubbles: true}}));
          }}
          return true;
        }})()
        """
    )
    if browser.vis("#btn-run-search"):
        browser.real_click("#btn-run-search", after_ms=300)
    else:
        browser.eval("document.querySelector('#btn-run-search')?.click(); true")
        browser.pump(300)
    if wait_for_cards:
        browser.wait_until(
            "document.querySelectorAll('#proposals-container .proposal-card').length >= 1",
            "at least 1 .proposal-card rendered in #proposals-container",
            timeout_ms=12000,
        )
        browser.pump(300)


def open_booking_modal(
    browser: ChromeCDPSession,
    card_selector: str = "#proposals-container .proposal-card",
) -> None:
    """Left-click the booking CTA on a proposal card and wait for `#booking-handoff-modal.is-open`."""
    cta_sel = f"{card_selector} a.btn-elal-book[data-elal-book-link='true']"
    browser.wait_until(
        f"window.__fvpTest.vis({json.dumps(cta_sel)})",
        f"visible booking CTA {cta_sel}",
        timeout_ms=10000,
    )
    browser.real_click(cta_sel, after_ms=350)
    browser.wait_until(
        "Boolean(document.querySelector('#booking-handoff-modal.is-open') && window.__fvpTest.vis('#booking-handoff-modal'))",
        "#booking-handoff-modal open and visible",
        timeout_ms=8000,
    )
    ok_top, top_desc = browser.element_at_center_is_inside("#booking-handoff-modal")
    assert ok_top, f"#booking-handoff-modal occluded! Top element at center: {top_desc}"


def open_favorites_view(browser: ChromeCDPSession) -> None:
    """Open `/?view=favorites` via the signed-in account dropdown (or mobile dock) and wait for workspace shell."""
    if not browser.eval(f"Boolean(({_FIND_FAVORITES_NAV_JS}))"):
        if browser.vis("#btn-header-account"):
            browser.real_click("#btn-header-account", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-favorites')",
                "account dropdown Favorites item visible",
                timeout_ms=6000,
            )
    browser.real_click_element_js(_FIND_FAVORITES_NAV_JS, what="Favorites nav button", after_ms=450)
    browser.eval(
        r"""
        (() => {
          const tabs = Array.from(document.querySelectorAll('[role="tab"], .m6-tab-btn, #m6-dedicated-view [role="tablist"] button'));
          const favTab = tabs.find((el) => window.__fvpTest.vis(el) && /^(♥\s*)?(מועדפים|Favorites|Shortlist)/i.test((el.textContent || '').trim()));
          if (favTab && favTab.getAttribute('aria-selected') !== 'true') favTab.click();
          return true;
        })()
        """
    )
    browser.wait_until(
        f"Boolean(({_FIND_WORKSPACE_JS}))",
        "Favorites dedicated workspace visible",
        timeout_ms=10000,
    )
    assert not browser.vis("#header-auth-popover"), "Account dropdown must close after navigating to Favorites"
    browser.pump(350)


def open_hunter_view(browser: ChromeCDPSession) -> None:
    """Open `/?view=hunter` via the signed-in account dropdown (or mobile More sheet) and wait for workspace shell."""
    if not browser.eval(f"Boolean(({_FIND_HUNTER_NAV_JS}))"):
        if browser.vis("#btn-header-account"):
            browser.real_click("#btn-header-account", after_ms=220)
            browser.wait_until(
                "window.__fvpTest.vis('#header-auth-popover') && window.__fvpTest.vis('#btn-open-hunter')",
                "account dropdown Seat Hunter item visible",
                timeout_ms=6000,
            )
        elif browser.vis("#btn-mobile-dock-more"):
            open_mobile_more_sheet(browser)
            browser.wait_until(
                "window.__fvpTest.vis('#btn-mobile-more-alerts')",
                "#btn-mobile-more-alerts visible inside mobile More sheet",
                timeout_ms=6000,
            )
            browser.real_click("#btn-mobile-more-alerts", after_ms=450)
            browser.wait_until(
                f"Boolean(({_FIND_WORKSPACE_JS}))",
                "Bonus-Seat Hunter dedicated workspace visible",
                timeout_ms=10000,
            )
            browser.pump(350)
            return
    browser.real_click_element_js(_FIND_HUNTER_NAV_JS, what="Bonus-Seat Hunter nav button", after_ms=450)
    browser.eval(
        r"""
        (() => {
          const tabs = Array.from(document.querySelectorAll('[role="tab"], .m6-tab-btn, #m6-dedicated-view [role="tablist"] button'));
          const hunterTab = tabs.find((el) => window.__fvpTest.vis(el) && /(צייד|התראות|Hunter|Alerts)/i.test((el.textContent || '').trim()));
          if (hunterTab && hunterTab.getAttribute('aria-selected') !== 'true') hunterTab.click();
          return true;
        })()
        """
    )
    browser.wait_until(
        f"Boolean(({_FIND_WORKSPACE_JS}))",
        "Bonus-Seat Hunter dedicated workspace visible",
        timeout_ms=10000,
    )
    assert not browser.vis("#header-auth-popover"), "Account dropdown must close after navigating to Hunter"
    browser.pump(350)


def assert_desktop_left_aligned(
    rect: dict[str, Any],
    vw: int,
    *,
    max_left_px: Optional[float] = None,
    context: str = "",
) -> None:
    """Assert that an element rect is visually anchored to the LEFT side of the viewport in RTL."""
    assert rect is not None and rect.get("visible"), f"[{context}] Element not visible: {rect}"
    left = float(rect["x"])
    right = float(rect["right"])
    right_margin = float(vw) - right
    assert left < right_margin, (
        f"[{context}] Expected left-aligned in RTL desktop (vw={vw}), got left={left:.1f} vs right_margin={right_margin:.1f} (rect={rect})"
    )
    if max_left_px is not None:
        assert left <= max_left_px, (
            f"[{context}] Expected left <= {max_left_px}px, got left={left:.1f}px (rect={rect})"
        )


def assert_desktop_zone_nav_left_aligned(
    browser: ChromeCDPSession,
    viewport_w: int = 1440,
    *,
    context: str = "",
) -> None:
    """Assert `.desktop-zone-nav` is genuinely left-anchored next to `.header-summary-pills` in RTL desktop.

    In RTL desktop `#app-header`, `#header-brand` sits on the right (inline-start) and
    `.header-summary-pills` sits on the left (inline-end). Because `#header-brand` is wider
    than `.header-summary-pills`, checking only `nav.x < vw - nav.right` passes vacuously
    under `justify-content: space-between`. Checking both `gap_to_pills` and `gap_to_brand`
    proves `.desktop-zone-nav` is pulled to the left side (`margin-inline-start: auto`).
    """
    nav_rect = browser.rect(".desktop-zone-nav")
    pills_rect = browser.rect(".header-summary-pills")
    brand_rect = browser.rect("#header-brand")

    assert nav_rect is not None and nav_rect.get("visible"), (
        f"[{context}] .desktop-zone-nav not visible: {nav_rect}"
    )
    assert pills_rect is not None and pills_rect.get("visible"), (
        f"[{context}] .header-summary-pills not visible: {pills_rect}"
    )
    assert brand_rect is not None and brand_rect.get("visible"), (
        f"[{context}] #header-brand not visible: {brand_rect}"
    )

    nav_x = float(nav_rect["x"])
    nav_right = float(nav_rect["right"])
    pills_right = float(pills_rect["right"])
    brand_x = float(brand_rect["x"])

    assert nav_x < (float(viewport_w) - nav_right), (
        f"[{context}] .desktop-zone-nav not on left half of vw={viewport_w}: "
        f"left={nav_x:.1f} vs right_margin={float(viewport_w) - nav_right:.1f} (nav={nav_rect})"
    )
    assert nav_right < brand_x, (
        f"[{context}] In RTL desktop, .desktop-zone-nav ({nav_rect}) must sit left of #header-brand ({brand_rect})"
    )

    gap_to_pills = nav_x - pills_right
    gap_to_brand = brand_x - nav_right
    assert -2.0 <= gap_to_pills <= 48.0, (
        f"[{context}] .desktop-zone-nav is not anchored next to .header-summary-pills: "
        f"gap_to_pills={gap_to_pills:.1f}px (expected in [-2.0, 48.0]), gap_to_brand={gap_to_brand:.1f}px "
        f"(nav={nav_rect}, pills={pills_rect}, brand={brand_rect})"
    )
    assert gap_to_brand > max(gap_to_pills * 1.5, 0.0) + 12.0, (
        f"[{context}] .desktop-zone-nav gap to #header-brand ({gap_to_brand:.1f}px) is not significantly larger "
        f"than gap to .header-summary-pills ({gap_to_pills:.1f}px) "
        f"(nav={nav_rect}, pills={pills_rect}, brand={brand_rect})"
    )


_ZERO_OF_100_RE = re.compile(r"(?<![\d.])0(?:\.0+)?/100")


def has_zero_of_100(text: str) -> bool:
    """Return True iff text contains a standalone 0/100 or 0.0/100 score (never matching 20/100, 56.0/100, 100/100)."""
    return bool(_ZERO_OF_100_RE.search(text or ""))


def assert_booking_modal_geometry(
    browser: ChromeCDPSession,
    *,
    vw: int,
    vh: int,
    is_mobile: bool,
    context: str = "",
) -> dict[str, Any]:
    """Enforce all `#booking-handoff-modal` zero-clipping & cheatsheet no-scroll invariants."""
    audit = browser.eval(
        """
        (() => {
          const m = document.querySelector('#booking-handoff-modal');
          if (!m) return {missing: true};
          const mr = m.getBoundingClientRect();
          const cs = document.querySelector('#booking-handoff-cheatsheet');
          const csInfo = cs ? {scrollH: cs.scrollHeight, clientH: cs.clientHeight} : null;
          const controls = Array.from(m.querySelectorAll('button, a, input[type="checkbox"]')).filter(
            (el) => el.offsetParent !== null || getComputedStyle(el).position === 'fixed'
          );
          const clipped = [];
          for (const el of controls) {
            const r = el.getBoundingClientRect();
            const ok = (
              r.width > 0 && r.height > 0 &&
              r.left >= -1 && r.right <= window.innerWidth + 1 &&
              r.top >= -1 && r.bottom <= window.innerHeight + 1
            );
            if (!ok) {
              clipped.push({
                tag: el.tagName,
                id: el.id || '',
                cls: el.className || '',
                text: (el.textContent || '').trim().slice(0, 40),
                rect: {left: r.left, right: r.right, top: r.top, bottom: r.bottom, w: r.width, h: r.height},
              });
            }
          }
          return {
            missing: false,
            isOpen: m.classList.contains('is-open') && !m.hidden,
            role: m.getAttribute('role'),
            ariaModal: m.getAttribute('aria-modal'),
            stepCount: m.querySelectorAll('.handoff-step').length,
            docScrollW: document.documentElement.scrollWidth,
            docClientW: document.documentElement.clientWidth,
            modalScrollW: m.scrollWidth,
            modalClientW: m.clientWidth,
            modalRect: {left: mr.left, right: mr.right, top: mr.top, bottom: mr.bottom, w: mr.width, h: mr.height},
            cheatsheet: csInfo,
            controlCount: controls.length,
            clipped,
            hasCopyBtn: Boolean(m.querySelector('#btn-handoff-copy-flights')),
            hasElalHomeLink: Boolean(m.querySelector('a#btn-handoff-elal-home')),
          };
        })()
        """
    )
    assert not audit.get("missing"), f"[{context}] #booking-handoff-modal missing"
    assert audit["isOpen"], f"[{context}] #booking-handoff-modal not open: {audit}"
    assert audit["role"] == "dialog" and audit["ariaModal"] == "true", f"[{context}] Dialog ARIA invalid: {audit}"
    assert audit["stepCount"] == 3, f"[{context}] Expected 3 .handoff-step items, got {audit['stepCount']}"
    assert audit["docScrollW"] <= audit["docClientW"] + 1, f"[{context}] Document horizontal overflow: {audit}"
    assert audit["modalScrollW"] <= audit["modalClientW"] + 1, f"[{context}] Modal horizontal overflow: {audit}"
    assert not audit["hasCopyBtn"], f"[{context}] Unexpected #btn-handoff-copy-flights inside booking modal"
    assert not audit["hasElalHomeLink"], f"[{context}] Unexpected a#btn-handoff-elal-home inside booking modal"
    assert audit["cheatsheet"] is not None, f"[{context}] #booking-handoff-cheatsheet missing from modal"
    assert audit["cheatsheet"]["scrollH"] <= audit["cheatsheet"]["clientH"] + 2, (
        f"[{context}] #booking-handoff-cheatsheet overflows vertically: {audit['cheatsheet']}"
    )
    assert audit["clipped"] == [], f"[{context}] Clipped interactive controls inside modal ({vw}x{vh}): {audit['clipped']}"

    mr = audit["modalRect"]
    assert mr["left"] >= -0.5 and mr["right"] <= vw + 0.5, f"[{context}] Modal outside horizontal viewport: {mr}"
    if is_mobile:
        assert abs(mr["bottom"] - vh) <= 3.0, f"[{context}] Mobile bottom sheet not anchored to bottom ({vh}): {mr}"
    else:
        assert mr["top"] > 10 and mr["bottom"] < vh - 10, f"[{context}] Desktop modal touches vertical edges: {mr}"
    return audit


def assert_calendar_geometry(
    browser: ChromeCDPSession,
    *,
    vw: int,
    vh: int,
    expected_dir: str = "rtl",
    expect_left_aligned: bool = False,
    expect_dual_columns: bool = True,
    context: str = "",
) -> dict[str, Any]:
    """Verify `#zone-calendar` open dialog geometry, columns, and optional left alignment."""
    audit = browser.eval(
        """
        (() => {
          const cz = document.querySelector('#zone-calendar');
          const moe = document.querySelector('#calendar-col-moe');
          const wp = document.querySelector('#calendar-col-workplace');
          const bd = document.querySelector('#calendar-modal-backdrop');
          if (!cz || !moe || !wp) return {missing: true};
          const cr = cz.getBoundingClientRect();
          const mr = moe.getBoundingClientRect();
          const wr = wp.getBoundingClientRect();
          return {
            missing: false,
            isOpen: !cz.hidden && cz.classList.contains('is-calendar-open'),
            position: getComputedStyle(cz).position,
            role: cz.getAttribute('role'),
            ariaModal: cz.getAttribute('aria-modal'),
            backdropVis: Boolean(bd && window.__fvpTest.vis(bd)),
            scrollW: cz.scrollWidth,
            clientW: cz.clientWidth,
            calRect: {x: cr.left, y: cr.top, right: cr.right, bottom: cr.bottom, w: cr.width, h: cr.height, visible: window.__fvpTest.vis(cz)},
            moeVis: window.__fvpTest.vis(moe),
            moeRect: {left: mr.left, right: mr.right, top: mr.top, width: mr.width},
            wpRect: {left: wr.left, right: wr.right, top: wr.top, width: wr.width},
          };
        })()
        """
    )
    assert not audit.get("missing"), f"[{context}] Calendar elements missing"
    assert audit["isOpen"], f"[{context}] #zone-calendar not open: {audit}"
    assert audit["position"] == "fixed", f"[{context}] #zone-calendar must be position:fixed: {audit}"
    assert audit["role"] == "dialog" and audit["ariaModal"] == "true", f"[{context}] Calendar ARIA invalid: {audit}"
    assert audit["backdropVis"], f"[{context}] #calendar-modal-backdrop must be visible"
    assert audit["scrollW"] <= audit["clientW"] + 1, f"[{context}] Calendar horizontal overflow: {audit}"

    cr = audit["calRect"]
    assert 56.0 <= cr["y"] <= 80.0, f"[{context}] Calendar top must be in [56, 80], got {cr['y']:.1f}"
    assert cr["bottom"] <= vh + 1.0, f"[{context}] Calendar bottom {cr['bottom']:.1f} exceeds vh={vh}"
    assert cr["x"] >= -1.0 and cr["right"] <= vw + 1.0, f"[{context}] Calendar outside horizontal viewport: {cr}"

    mr = audit["moeRect"]
    wr = audit["wpRect"]
    assert wr["width"] > 140.0, f"[{context}] Workplace calendar column too narrow: wp={wr}"
    if expect_dual_columns:
        assert audit["moeVis"], f"[{context}] Expected #calendar-col-moe visible in MoE family mode: {audit}"
        assert abs(mr["top"] - wr["top"]) <= 2.0, f"[{context}] Calendar columns not side-by-side: moe={mr}, wp={wr}"
        assert mr["width"] > 140.0, f"[{context}] MoE calendar column too narrow: moe={mr}"
        if expected_dir == "rtl":
            assert mr["left"] >= wr["right"] - 1.5, f"[{context}] Expected MoE right of Workplace in RTL: moe={mr}, wp={wr}"
        else:
            assert mr["right"] <= wr["left"] + 1.5, f"[{context}] Expected MoE left of Workplace in LTR: moe={mr}, wp={wr}"

    if expect_left_aligned:
        assert_desktop_left_aligned(cr, vw, max_left_px=40.0, context=f"{context} #zone-calendar")
    return audit

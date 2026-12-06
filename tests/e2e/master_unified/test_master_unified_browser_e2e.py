"""Black-box Browser E2E & Deterministic Screenshot Suite for the 4-Phase Master Plan.

PURE `pytest` FUNCTIONS ONLY — ZERO `unittest.TestCase` classes and ZERO `load_tests`,
preserving the exact 400 legacy unittest count in `tests/e2e/run_e2e.py`.

Uses isolated temporary SQLite databases via `M7TestEnv` (ZERO touches to `data/vacation_planner.db`)
and headless Chrome CDP via `ChromeCDPSession`. When `FVP_E2E_SCREENSHOT_DIR` is set, captures all
9 clear PNG screenshots specified in SPEC.md §5:
  01_desktop_flexible_range_popover.png
  02_desktop_flexible_range_results.png
  03_desktop_smart_search_weekends.png
  04_desktop_hot_card_and_help_strip.png
  05_desktop_demand_heatmap_matrix.png
  06_mobile_390_smart_weekends.png
  07_mobile_360_flexible_range.png
  08_mobile_390_demand_heatmap_cards.png
  09_mobile_390_hot_card_help_strip.png
"""

from __future__ import annotations

import ast
import hashlib
import json
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from tests.e2e.m7_upgrade.harness import (
    ChromeCDPSession,
    M7TestEnv,
    open_desktop_menu,
    open_mobile_more_sheet,
    toggle_locale_via_ui,
)
from tests.e2e.prod_improvements.helpers import (
    cdp_move_mouse,
    cdp_settle_and_assert_clean,
    open_booking_modal,
    wait_spa_boot,
)

THIS_FILE = Path(__file__).resolve()

# Deterministic 2027 dates well inside the 12-month horizon from 2026-12-05
AUG_YM = "2027-08"
SEP_YM = "2027-09"
OCT_YM = "2027-10"
PESACH_DEP = "2027-04-21"
PESACH_RET = "2027-04-28"


# ---------------------------------------------------------------------------
# Controlled Isolated Demo Data Seeder (ZERO touches to data/vacation_planner.db)
# ---------------------------------------------------------------------------
def _visitor_hash(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _seed_user(repo: Any, uid: str, email: str) -> str:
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
    repo: Any,
    user_id: str,
    dest_iatas: list[str],
    expanded_iatas: list[str],
    *,
    window_start: str,
    window_end: str,
    created_at: str,
    date_selection_mode: str = "SPECIFIC_DATES",
    holiday_code: str | None = None,
) -> None:
    aid = f"demo-al-{uuid.uuid4().hex[:10]}"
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
            VALUES (?, ?, ?, 'TLV', ?, ?, ?, ?, ?, ?, 4, 8, 2, 'BOTH_DIRECTIONS', '["ECONOMY"]', 'ACTIVE', ?, ?, ?)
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
                tok,
                created_at,
                created_at,
            ),
        )


def _seed_favorite(
    repo: Any,
    user_id: str,
    dest_iata: str,
    *,
    dep_date: str,
    ret_date: str,
    created_at: str,
    holiday_code: str | None = None,
) -> None:
    fid = f"demo-fav-{uuid.uuid4().hex[:10]}"
    fp = hashlib.sha256(f"{fid}-{dest_iata}-{dep_date}".encode("utf-8")).hexdigest()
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
                created_at,
                created_at,
            ),
        )


def _seed_event(
    repo: Any,
    *,
    event_type: str,
    event_date: str,
    visitor_seed: str,
    user_id: str | None = None,
    dest_iata: str,
    destinations: list[str],
    travel_month: str | None = None,
    holiday_code: str | None = None,
    is_zero_bonus: int = 0,
    metadata: dict[str, Any] | None = None,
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
                json.dumps(destinations),
                int(is_zero_bonus),
                "ELAL_BOOKING" if event_type == "outbound_booking_click" else None,
                json.dumps(metadata or {}),
                f"{event_date} 12:00:00",
            ),
        )


def _flight(
    dest: str,
    flight_date: str,
    direction: str,
    flight_number: str,
    *,
    dep_time: str | None = None,
    arr_time: str | None = None,
    econ: int | str = "2+",
    biz: int | str = 0,
) -> dict[str, Any]:
    is_out = direction == "OUTBOUND"
    is_sat = date.fromisoformat(flight_date).weekday() == 5
    resolved_dep = dep_time if dep_time is not None else ("22:00" if is_sat else "08:00")
    resolved_arr = arr_time if arr_time is not None else ("02:00" if is_sat else "11:30")
    return {
        "origin_iata": "TLV" if is_out else dest,
        "destination_iata": dest,
        "direction": direction,
        "flight_date": flight_date,
        "flight_number": flight_number,
        "operating_carrier": "LY",
        "departure_time_local": resolved_dep,
        "arrival_time_local": resolved_arr,
        "economy_seats": econ,
        "premium_seats": 0,
        "business_seats": biz,
        "source_url": "https://www.elal.com/rbddataclients/#live",
    }


def _seed_master_demo_env(env: M7TestEnv) -> None:
    """Seed deterministic flights + multi-actor demand on isolated temp SQLite DB."""
    guest = env.make_guest_client()
    env.clear_all_bonus_rows()

    flights: list[dict[str, Any]] = [
        # 1. Thailand flexible range (Aug-Oct 2027, 12-16 nights)
        _flight("BKK", "2027-08-03", "OUTBOUND", "LY081", dep_time="22:30", arr_time="13:55"),
        _flight("BKK", "2027-08-17", "INBOUND", "LY082", dep_time="23:55", arr_time="06:45"),
        _flight("HKT", "2027-09-05", "OUTBOUND", "LY087", dep_time="22:15", arr_time="13:30"),
        _flight("HKT", "2027-09-18", "INBOUND", "LY088", dep_time="23:30", arr_time="06:20"),
        _flight("BKK", "2027-10-14", "OUTBOUND", "LY081", dep_time="22:30", arr_time="13:55"),
        _flight("BKK", "2027-10-29", "INBOUND", "LY082", dep_time="23:55", arr_time="06:45"),
        # 2. May 2027 weekends (Thu-Sat, Thu-Sun, Wed-Sun, Fri-Sun) for FCO, ATH, BUD
        _flight("FCO", "2027-05-05", "OUTBOUND", "LY381"),
        _flight("FCO", "2027-05-06", "OUTBOUND", "LY381"),
        _flight("FCO", "2027-05-07", "OUTBOUND", "LY381"),
        _flight("FCO", "2027-05-08", "INBOUND", "LY382", dep_time="21:30", arr_time="01:55"),
        _flight("FCO", "2027-05-09", "INBOUND", "LY382", dep_time="20:45", arr_time="01:10"),
        _flight("ATH", "2027-05-13", "OUTBOUND", "LY541"),
        _flight("ATH", "2027-05-15", "INBOUND", "LY542", dep_time="21:10", arr_time="23:15"),
        _flight("BUD", "2027-05-20", "OUTBOUND", "LY2365"),
        _flight("BUD", "2027-05-22", "INBOUND", "LY2366", dep_time="21:00", arr_time="01:15"),
        # 3. Pesach 2027 (Apr 21-28) for FCO & ATH (holiday heatmap launch)
        _flight("FCO", PESACH_DEP, "OUTBOUND", "LY381"),
        _flight("FCO", PESACH_RET, "INBOUND", "LY382"),
        _flight("ATH", PESACH_DEP, "OUTBOUND", "LY541"),
        _flight("ATH", PESACH_RET, "INBOUND", "LY542"),
        # 4. August 2027: FCO (HOT + FEW live seats), ATH (HIGH + FEW), BUD & OTP (QUIET + MANY), CDG (HOT + NONE)
        _flight("FCO", "2027-08-08", "OUTBOUND", "LY381", biz="2+"),
        _flight("FCO", "2027-08-15", "INBOUND", "LY382", biz="2+"),
        _flight("ATH", "2027-08-10", "OUTBOUND", "LY541"),
        _flight("ATH", "2027-08-17", "INBOUND", "LY542"),
    ]
    for day in range(2, 10):
        flights.append(_flight("BUD", date(2027, 8, day).isoformat(), "OUTBOUND", "LY2365"))
        flights.append(_flight("BUD", date(2027, 8, day + 7).isoformat(), "INBOUND", "LY2366"))
        flights.append(_flight("OTP", date(2027, 8, day).isoformat(), "OUTBOUND", "LY573"))
        flights.append(_flight("OTP", date(2027, 8, day + 7).isoformat(), "INBOUND", "LY574"))

    sync_resp = guest.post(
        "/api/v1/elal-bonus/sync",
        json={
            "origin": "TLV",
            "destinations": ["BKK", "HKT", "FCO", "ATH", "BUD", "OTP"],
            "start_date": "2027-04-01",
            "end_date": "2027-10-31",
            "force_refresh": True,
            "rbd_payload": flights,
        },
    )
    assert sync_resp.status_code == 200, f"Demo sync failed: {sync_resp.status_code} {sync_resp.text}"

    # Seed realistic multi-actor demand within last 30 days of today
    repo = guest.router.repository
    recent_date = (date.today() - timedelta(days=3)).isoformat()
    created_at = f"{recent_date} 10:00:00"

    # FCO in 2027-08: HOT (10 distinct users: alerts + favorites + booking clicks + searches -> score 100)
    for i in range(1, 11):
        uid = _seed_user(repo, f"demo-fco-{i}", f"fco.demo{i}@example.com")
        _seed_alert(
            repo, uid, ["ROM"], ["FCO"],
            window_start="2027-08-05", window_end="2027-08-20", created_at=created_at,
        )
        _seed_favorite(repo, uid, "FCO", dep_date="2027-08-08", ret_date="2027-08-15", created_at=created_at)
        _seed_event(
            repo, event_type="outbound_booking_click", event_date=recent_date,
            visitor_seed=f"v-fco-c-{i}", user_id=uid, dest_iata="FCO", destinations=["FCO"],
            travel_month=AUG_YM,
        )
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-fco-s-{i}", user_id=uid, dest_iata="FCO", destinations=["FCO"],
            travel_month=AUG_YM,
        )

    # CDG in 2027-08: HOT + 0 live seats (sold-out peak demand -> zero-result calm_alternatives)
    for i in range(1, 11):
        uid = _seed_user(repo, f"demo-cdg-{i}", f"cdg.demo{i}@example.com")
        _seed_alert(
            repo, uid, ["PAR"], ["CDG"],
            window_start="2027-08-05", window_end="2027-08-20", created_at=created_at,
        )
        _seed_event(
            repo, event_type="outbound_booking_click", event_date=recent_date,
            visitor_seed=f"v-cdg-c-{i}", user_id=uid, dest_iata="CDG", destinations=["CDG"],
            travel_month=AUG_YM,
        )
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-cdg-s-{i}", user_id=uid, dest_iata="CDG", destinations=["CDG"],
            travel_month=AUG_YM, is_zero_bonus=1,
        )

    # LHR, JFK, MAD, AMS in 2027-08: top HOT peers so ATH (#7 of ~23, ~70th pct) lands cleanly in HIGH (score ~57, NOT HOT!)
    for hot_metro, hot_iata, count in (("LON", "LHR", 9), ("NYC", "JFK", 9), ("MAD", "MAD", 9), ("AMS", "AMS", 9)):
        for i in range(1, count + 1):
            uid = _seed_user(repo, f"demo-{hot_iata.lower()}-{i}", f"{hot_iata.lower()}.demo{i}@example.com")
            _seed_alert(
                repo, uid, [hot_metro], [hot_iata],
                window_start="2027-08-05", window_end="2027-08-20", created_at=created_at,
            )
            _seed_favorite(repo, uid, hot_iata, dep_date="2027-08-08", ret_date="2027-08-15", created_at=created_at)
            _seed_event(
                repo, event_type="search_executed", event_date=recent_date,
                visitor_seed=f"v-{hot_iata.lower()}-s-{i}", user_id=uid, dest_iata=hot_iata, destinations=[hot_iata],
                travel_month=AUG_YM,
            )

    # ATH in 2027-08: HIGH (score ~60, strictly below P80 -> NO .card-demand-chip!)
    for i in range(1, 8):
        uid = _seed_user(repo, f"demo-ath-{i}", f"ath.demo{i}@example.com")
        _seed_alert(
            repo, uid, ["ATH"], ["ATH"],
            window_start="2027-08-05", window_end="2027-08-20", created_at=created_at,
        )
        _seed_favorite(repo, uid, "ATH", dep_date="2027-08-10", ret_date="2027-08-17", created_at=created_at)
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-ath-s-{i}", user_id=uid, dest_iata="ATH", destinations=["ATH"],
            travel_month=AUG_YM,
        )

    # OTP in 2027-08: MODERATE (score ~35)
    for i in range(1, 6):
        uid = _seed_user(repo, f"demo-otp-{i}", f"otp.demo{i}@example.com")
        _seed_alert(
            repo, uid, ["OTP"], ["OTP"],
            window_start="2027-08-05", window_end="2027-08-20", created_at=created_at,
        )
        _seed_favorite(repo, uid, "OTP", dep_date="2027-08-04", ret_date="2027-08-11", created_at=created_at)
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-otp-s-{i}", user_id=uid, dest_iata="OTP", destinations=["OTP"],
            travel_month=AUG_YM,
        )

    # BUD in 2027-08 & 2027-09: QUIET with MANY live seats (calm_alternatives target!)
    for ym in (AUG_YM, SEP_YM):
        for i in range(1, 4):
            uid = _seed_user(repo, f"demo-bud-{ym}-{i}", f"bud.{ym}.{i}@example.com")
            _seed_event(
                repo, event_type="search_executed", event_date=recent_date,
                visitor_seed=f"v-bud-{ym}-{i}", user_id=uid, dest_iata="BUD", destinations=["BUD"],
                travel_month=ym,
            )

    # Additional quiet/moderate background cells so P80 holds strictly to top 3 HOT cells (FCO, CDG, LHR)
    for bg_iata, bg_ym in (("VIE", AUG_YM), ("VIE", SEP_YM), ("BCN", SEP_YM), ("LIS", OCT_YM), ("PRG", OCT_YM)):
        for i in range(1, 4):
            _seed_event(
                repo, event_type="search_executed", event_date=recent_date,
                visitor_seed=f"v-bg-{bg_iata}-{bg_ym}-{i}", dest_iata=bg_iata, destinations=[bg_iata],
                travel_month=bg_ym,
            )

    # BKK across Aug-Oct via flex_window_months (MODERATE/HIGH across 3 months)
    for i in range(1, 5):
        uid = _seed_user(repo, f"demo-bkk-{i}", f"bkk.demo{i}@example.com")
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-bkk-s-{i}", user_id=uid, dest_iata="BKK", destinations=["BKK", "HKT"],
            travel_month=AUG_YM,
            metadata={"date_window_mode": "FLEXIBLE_RANGE", "flex_window_months": [AUG_YM, SEP_YM, OCT_YM]},
        )

    # PESACH holiday demand on FCO (HOT) and ATH (HIGH)
    for i in range(1, 8):
        uid = _seed_user(repo, f"demo-pesach-{i}", f"pesach.demo{i}@example.com")
        _seed_alert(
            repo, uid, ["ROM"], ["FCO"],
            window_start=PESACH_DEP, window_end=PESACH_RET, created_at=created_at,
            date_selection_mode="HOLIDAY_DIRECT_INTENT", holiday_code="PESACH",
        )
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-pesach-fco-{i}", user_id=uid, dest_iata="FCO", destinations=["FCO"],
            travel_month="2027-04", holiday_code="PESACH",
        )
    for i in range(1, 5):
        uid = _seed_user(repo, f"demo-pesach-ath-{i}", f"pesach.ath{i}@example.com")
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-pesach-ath-{i}", user_id=uid, dest_iata="ATH", destinations=["ATH"],
            travel_month="2027-04", holiday_code="PESACH",
        )

    # Non-workplace holiday (SUMMER_AUGUST) on FCO reusing demo-fco-1..5 so 2027-08 actor count stays unchanged
    for i in range(1, 6):
        _seed_event(
            repo, event_type="search_executed", event_date=recent_date,
            visitor_seed=f"v-fco-s-{i}", user_id=f"demo-fco-{i}", dest_iata="FCO", destinations=["FCO"],
            travel_month=AUG_YM, holiday_code="SUMMER_AUGUST",
        )


def _install_search_spy(browser: ChromeCDPSession) -> None:
    browser.eval(
        """
        (() => {
          window.__masterSearchReqs = [];
          if (window.__masterSpyInstalled) return true;
          window.__masterSpyInstalled = true;
          const origFetch = window.fetch.bind(window);
          window.fetch = function(input, init) {
            try {
              const url = typeof input === 'string' ? input : (input && input.url) || '';
              const method = ((init && init.method) || 'GET').toUpperCase();
              if (method === 'POST' && url.includes('/api/v1/vacations/search')) {
                let body = null;
                if (init && typeof init.body === 'string') {
                  try { body = JSON.parse(init.body); } catch (_e) {}
                }
                window.__masterSearchReqs.push({ url, method, body, ts: Date.now() });
              }
            } catch (_e) {}
            return origFetch.apply(this, arguments);
          };
          return true;
        })()
        """
    )


def _search_reqs(browser: ChromeCDPSession) -> list[dict[str, Any]]:
    return list(browser.eval("window.__masterSearchReqs || []") or [])


def _snap(browser: ChromeCDPSession, stem: str) -> None:
    cdp_move_mouse(browser, 2, 2, after_ms=60)
    browser.eval(
        """
        (async () => {
          if (document.fonts && document.fonts.ready) {
            try { await document.fonts.ready; } catch (_e) {}
          }
          await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          return true;
        })()
        """
    )
    browser.capture_screenshot(stem, full_page=False)


def _assert_no_overflow(browser: ChromeCDPSession, context: str) -> None:
    ov = browser.eval("document.documentElement.scrollWidth - window.innerWidth")
    assert int(ov or 0) <= 1, f"[{context}] Horizontal overflow detected: {ov}px"


def _assert_flex_dur_pills_no_clipping(browser: ChromeCDPSession, context: str) -> None:
    """Assert all 4 `.flex-dur-pill` chips render with ZERO horizontal text clipping."""
    pills = browser.eval(
        """
        (() => {
          const btns = Array.from(document.querySelectorAll('#flex-duration-presets .flex-dur-pill, #flex-duration-presets button'));
          return btns.map((b) => ({
            dur: b.getAttribute('data-flex-dur') || '',
            text: (b.textContent || '').trim(),
            scrollWidth: b.scrollWidth,
            clientWidth: b.clientWidth,
            visible: window.__fvpTest.vis(b),
          }));
        })()
        """
    )
    assert isinstance(pills, list) and len(pills) == 4, f"[{context}] Expected 4 flex-dur-pill chips, got {pills}"
    for p in pills:
        assert p["visible"] is True, f"[{context}] Flex pill hidden: {p}"
        assert p["scrollWidth"] <= p["clientWidth"] + 1, (
            f"[{context}] Flex pill text clipped (scrollWidth > clientWidth + 1): {p}"
        )


def _select_destinations(browser: ChromeCDPSession, codes: list[str]) -> None:
    if not browser.vis("#dest-picker-popover"):
        browser.real_click("#btn-dest-picker-toggle", after_ms=180)
        browser.wait_until("window.__fvpTest.vis('#dest-picker-popover')", "dest popover open")
    if browser.vis("#btn-dest-popover-reset"):
        browser.real_click("#btn-dest-popover-reset", after_ms=140)
    for code in codes:
        sel = f'#dest-picker-popover [data-dest-option="{code}"]'
        exists = browser.eval(f"Boolean(document.querySelector({json.dumps(sel)}))")
        if exists:
            browser.real_click(sel, after_ms=120)
        else:
            # Fallback via quick chip or select-destination option
            browser.eval(
                f"""
                (() => {{
                  const s = document.getElementById('select-destination');
                  if (s) {{
                    Array.from(s.options).forEach((o) => {{
                      if (o.value === {json.dumps(code)}) o.selected = true;
                      if (o.value === 'ANYWHERE') o.selected = false;
                    }});
                    s.dispatchEvent(new Event('change', {{ bubbles: true }}));
                  }}
                  return true;
                }})()
                """
            )
            browser.pump(100)
    if browser.vis("#btn-dest-popover-done"):
        browser.real_click("#btn-dest-popover-done", after_ms=180)


def _trigger_help_strip_on_card(browser: ChromeCDPSession, card_selector: str) -> None:
    open_booking_modal(browser, card_selector)
    browser.eval(
        """
        (() => {
          const cta = document.querySelector('#booking-handoff-cta-group a[data-handoff-cta]');
          if (cta) cta.addEventListener('click', (e) => e.preventDefault(), { once: true });
          return true;
        })()
        """
    )
    browser.real_click("#booking-handoff-cta-group a[data-handoff-cta]", after_ms=300)
    if browser.vis("#btn-close-booking-handoff"):
        browser.real_click("#btn-close-booking-handoff", after_ms=180)
    browser.wait_until(
        f"Boolean(document.querySelector({json.dumps(card_selector + ' details.award-help-strip')}))",
        "award-help-strip injected on card",
        timeout_ms=8000,
    )
    browser.real_click(f"{card_selector} .award-help-strip-summary", after_ms=220)
    browser.wait_until(
        f"Boolean(document.querySelector({json.dumps(card_selector + ' details.award-help-strip')})?.open)",
        "award-help-strip opened",
        timeout_ms=6000,
    )


# ---------------------------------------------------------------------------
# Test 1: Desktop 1440x900 — All 6 Sub-Modes, State Persistence, Dirty CTA, Screenshots 01-03
# ---------------------------------------------------------------------------
def test_master_e2e_desktop_six_modes_state_dirty_cta_and_screenshots_01_to_03() -> None:
    with M7TestEnv() as env:
        _seed_master_demo_env(env)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_spy(browser)
            browser.pump(250)

            # Sub-mode 1: Specific Exact Dates (default)
            assert browser.vis("#controls-date-window-mode") is True
            assert browser.eval("document.querySelector('#btn-dw-mode-exact')?.getAttribute('aria-checked')") == "true"

            # Sub-mode 2: Flexible Range -> pick Aug-Oct 2027 & Two Weeks (12-16)
            browser.real_click("#btn-dw-mode-flexible", after_ms=200)
            assert browser.vis("#controls-flexible-range") is True
            _assert_flex_dur_pills_no_clipping(browser, "desktop_1440_he")
            browser.real_click('#flex-duration-presets [data-flex-dur="TWO_WEEKS"]', after_ms=160)

            # Open Flexible Range Popover, pick Aug & Oct 2027 months -> capture screenshot 01
            browser.real_click("#btn-flex-window-trigger", after_ms=220)
            browser.wait_until("window.__fvpTest.vis('#date-range-popover')", "flex popover visible")
            browser.wait_until(
                "Boolean(document.querySelector('.drp-month-range-grid [data-drp-month-ym=\"2027-08\"]'))",
                "month grid 2027-08 visible",
            )
            browser.real_click('.drp-month-range-grid [data-drp-month-ym="2027-08"]', after_ms=150)
            browser.real_click('.drp-month-range-grid [data-drp-month-ym="2027-10"]', after_ms=180)
            _assert_no_overflow(browser, "desktop_flex_popover")
            _snap(browser, "01_desktop_flexible_range_popover")

            # Confirm popover (ZERO auto-search!)
            browser.real_click("#date-range-popover [data-drp-close]", after_ms=200)
            assert len(_search_reqs(browser)) == 0, "Popover confirm MUST NOT auto-search"

            # Select Thailand (BKK + HKT) -> still ZERO auto-search
            _select_destinations(browser, ["BKK", "HKT"])
            assert len(_search_reqs(browser)) == 0, "Destination selection MUST NOT auto-search"

            # Click #btn-run-search -> executes 1 FLEXIBLE_RANGE search -> capture screenshot 02
            browser.real_click("#btn-run-search", after_ms=350)
            browser.wait_until(
                "(window.__masterSearchReqs || []).length === 1 && document.querySelectorAll('#proposals-container .proposal-card').length >= 2",
                "Thailand flexible range results rendered",
                timeout_ms=12000,
            )
            req0 = _search_reqs(browser)[0]["body"]
            assert req0["date_window_mode"] == "FLEXIBLE_RANGE", req0
            assert req0["min_trip_nights"] == 12 and req0["max_trip_nights"] == 16, req0
            assert req0["specific_departure_date"] == "2027-08-01" and req0["specific_return_date"] == "2027-10-31", req0
            card_dests = set(
                browser.eval(
                    "Array.from(document.querySelectorAll('#proposals-container .proposal-card')).map((c) => c.getAttribute('data-destination-iata'))"
                )
            )
            assert {"BKK", "HKT"}.issubset(card_dests), card_dests
            _assert_no_overflow(browser, "desktop_flex_results")
            _snap(browser, "02_desktop_flexible_range_results")

            # Verify Dirty CTA ('עדכן תוצאות') on changing flex duration pill -> zero auto-search, clears on revert
            browser.real_click('#flex-duration-presets [data-flex-dur="SHORT"]', after_ms=180)
            assert len(_search_reqs(browser)) == 1, "Changing flex duration MUST NOT auto-search"
            assert browser.eval("document.getElementById('btn-run-search').classList.contains('is-search-dirty')") is True
            browser.real_click('#flex-duration-presets [data-flex-dur="TWO_WEEKS"]', after_ms=180)
            assert browser.eval("document.getElementById('btn-run-search').classList.contains('is-search-dirty')") is False

            # Sub-modes 3, 4, 5: ✨ חיפוש חכם (Best value / Weekends / Holidays & bridges)
            browser.real_click("#tab-mode-holiday", after_ms=200)
            assert browser.vis("#smart-preset-pills") is True
            assert browser.eval("document.getElementById('btn-smart-best-year')?.getAttribute('aria-checked')") == "true"

            # Switch to 🗓️ סופ״שים -> default ±1 day (Wed-Sun), zero auto-search, Dirty CTA active
            browser.real_click("#btn-smart-weekends", after_ms=200)
            assert browser.vis("#controls-weekend-flex") is True
            assert browser.eval("document.querySelector('#weekend-flex-pills [data-weekend-flex=\"1\"]')?.getAttribute('aria-checked')") == "true"
            assert len(_search_reqs(browser)) == 1, "Switching to Weekends MUST NOT auto-search"
            assert browser.eval("document.getElementById('btn-run-search').classList.contains('is-search-dirty')") is True

            # Clear destinations to ANYWHERE and run Weekends search -> capture screenshot 03
            if browser.vis("#btn-dest-clear-all"):
                browser.real_click("#btn-dest-clear-all", after_ms=160)
            browser.real_click("#btn-run-search", after_ms=350)
            browser.wait_until(
                "(window.__masterSearchReqs || []).length === 2 && document.querySelectorAll('#proposals-container .proposal-card').length >= 3",
                "Weekends results rendered",
                timeout_ms=12000,
            )
            req1 = _search_reqs(browser)[1]["body"]
            assert req1["direct_holiday_code"] == "WEEKEND_GETAWAY", req1
            _assert_no_overflow(browser, "desktop_smart_weekends")
            _snap(browser, "03_desktop_smart_search_weekends")

            # Sub-mode 5: 🎉 חגים וגשרים reveals #holiday-picker-wrap with #select-direct-holiday
            browser.real_click("#btn-smart-holidays", after_ms=180)
            assert browser.vis("#holiday-picker-wrap") is True
            assert browser.vis("#select-direct-holiday") is True

            # Sub-mode 6: 🛫 כיוון אחד, then switch back to 📅 תאריכים and confirm Flexible Range state persisted!
            browser.real_click("#tab-mode-oneway", after_ms=180)
            assert browser.vis("#controls-one-way-direction") is True
            browser.real_click("#tab-mode-specific", after_ms=180)
            assert browser.vis("#controls-flexible-range") is True
            assert browser.eval("document.querySelector('#flex-duration-presets [data-flex-dur=\"TWO_WEEKS\"]')?.classList.contains('active')") is True
            assert len(_search_reqs(browser)) == 2, "Tab switching MUST NOT auto-search"

            # Verify EN LTR locale switch cleanliness + zero clipping on all 4 .flex-dur-pill chips in EN
            toggle_locale_via_ui(browser)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "ltr"
            assert "Smart" in browser.text("#tab-mode-holiday")
            _assert_flex_dur_pills_no_clipping(browser, "desktop_1440_en")
            _assert_no_overflow(browser, "desktop_en_ltr")
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", context="master_desktop_six_modes")


# ---------------------------------------------------------------------------
# Test 2: Desktop 1440x900 — HOT Badge (HOT only, NOT HIGH), Help Strip, Heatmap Matrix, Screenshots 04-05
# ---------------------------------------------------------------------------
def test_master_e2e_desktop_hot_card_help_strip_heatmap_and_screenshots_04_05() -> None:
    with M7TestEnv() as env:
        _seed_master_demo_env(env)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_spy(browser)

            # Search Aug 2027 (ROM + ATH) via flexible range to get both HOT (FCO) and HIGH (ATH) cards
            browser.eval("window.FVP_BRIDGE.setDateWindowMode('FLEXIBLE_RANGE'); true")
            browser.pump(120)
            browser.real_click("#btn-flex-window-trigger", after_ms=200)
            browser.real_click('.drp-month-range-grid [data-drp-month-ym="2027-08"]', after_ms=150)
            browser.real_click("#date-range-popover [data-drp-close]", after_ms=180)
            _select_destinations(browser, ["ROM", "ATH"])
            browser.real_click("#btn-run-search", after_ms=350)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 2",
                "FCO + ATH Aug 2027 results rendered",
                timeout_ms=12000,
            )

            # Verify HOT badge on FCO ONLY, and ZERO .card-demand-chip on HIGH ATH!
            tier_audit = browser.eval(
                """
                (() => {
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  return cards.map((c) => ({
                    dest: c.getAttribute('data-destination-iata'),
                    tier: c.getAttribute('data-demand-tier') || '',
                    hasChip: Boolean(c.querySelector('.card-demand-chip')),
                    chipText: (c.querySelector('.card-demand-chip')?.textContent || '').trim(),
                  }));
                })()
                """
            )
            fco_card = next((c for c in tier_audit if c["dest"] == "FCO"), None)
            ath_card = next((c for c in tier_audit if c["dest"] == "ATH"), None)
            assert fco_card is not None and fco_card["tier"] == "HOT", tier_audit
            assert fco_card["hasChip"] is True and "ביקוש גבוה" in fco_card["chipText"], fco_card
            assert ath_card is not None and ath_card["tier"] == "HIGH", tier_audit
            assert ath_card["hasChip"] is False, f"HIGH card must NOT render .card-demand-chip: {ath_card}"

            # Open booking modal CTA on FCO HOT card -> inject & open details.award-help-strip -> screenshot 04
            fco_sel = '#proposals-container .proposal-card[data-destination-iata="FCO"]'
            _trigger_help_strip_on_card(browser, fco_sel)
            strip_info = browser.eval(
                f"""
                (() => {{
                  const card = document.querySelector({json.dumps(fco_sel)});
                  const strip = card.querySelector(':scope > details.award-help-strip');
                  const hotLi = strip.querySelector('li.award-help-reason-hot');
                  return {{
                    reasonCount: strip.querySelectorAll('.award-help-reasons li').length,
                    hasHotReason: Boolean(hotLi),
                    hotReasonText: hotLi ? (hotLi.textContent || '').trim() : '',
                    hasAlertBtn: Boolean(strip.querySelector('.award-help-alert-btn')),
                    hasHeatmapBtn: Boolean(strip.querySelector('.award-help-heatmap-btn')),
                    syncedAt: document.getElementById('inventory-freshness-banner')?.getAttribute('data-inventory-synced-at') || '',
                  }};
                }})()
                """
            )
            assert strip_info["hasHotReason"] is True, strip_info
            assert strip_info["reasonCount"] == 4, strip_info  # 1 peak-demand + 3 original reasons
            assert "ביקוש שיא" in strip_info["hotReasonText"], strip_info
            assert "()" not in strip_info["hotReasonText"], strip_info
            assert strip_info["hasAlertBtn"] is True and strip_info["hasHeatmapBtn"] is True, strip_info

            browser.eval(f"document.querySelector({json.dumps(fco_sel)})?.scrollIntoView({{block:'center'}}); true")
            browser.pump(180)
            _assert_no_overflow(browser, "desktop_hot_card_help_strip")
            _snap(browser, "04_desktop_hot_card_and_help_strip")

            # Click .award-help-heatmap-btn -> opens #demand-heatmap-view
            browser.real_click(f"{fco_sel} .award-help-heatmap-btn", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#demand-heatmap-view') && document.querySelectorAll('.demand-heatmap-table .dh-cell-btn').length > 0",
                "desktop demand heatmap matrix visible",
                timeout_ms=10000,
            )
            # Show all destinations (including CDG sold-out HOT) so all 4 tiers + ✓/— appear in screenshot 05
            if browser.eval("Boolean(document.getElementById('dh-only-available')?.checked)"):
                browser.real_click("#dh-only-available", after_ms=250)
                browser.wait_until(
                    "Boolean(document.querySelector('.dh-cell-btn[data-dest=\"CDG\"][data-col=\"2027-08\"]'))",
                    "CDG sold-out cell visible after unchecking only_available",
                    timeout_ms=6000,
                )

            # Click FCO / 2027-08 cell -> opens #dh-cell-action-panel -> capture screenshot 05
            browser.real_click('.dh-cell-btn[data-dest="FCO"][data-col="2027-08"]', after_ms=220)
            browser.wait_until("window.__fvpTest.vis('#dh-cell-action-panel')", "action panel open")
            _assert_no_overflow(browser, "desktop_demand_heatmap_matrix")
            _snap(browser, "05_desktop_demand_heatmap_matrix")

            # Live EN locale toggle inside demand heatmap view (onLocaleChanged)
            toggle_locale_via_ui(browser)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "ltr"
            assert browser.vis("#demand-heatmap-view") is True
            toggle_locale_via_ui(browser)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "rtl"

            # Click #dh-btn-search-cell -> Immediate FLEXIBLE_RANGE search with metro normalization FCO -> ROM!
            reqs_before = len(_search_reqs(browser))
            browser.real_click('.dh-cell-btn[data-dest="FCO"][data-col="2027-08"]', after_ms=180)
            browser.real_click("#dh-btn-search-cell", after_ms=350)
            browser.wait_until(
                f"(window.__masterSearchReqs || []).length === {reqs_before + 1} && !document.body.classList.contains('m6-dedicated-active')",
                "heatmap month cell launched immediate flexible search",
                timeout_ms=12000,
            )
            hm_req = _search_reqs(browser)[-1]["body"]
            assert hm_req["date_window_mode"] == "FLEXIBLE_RANGE", hm_req
            assert hm_req["specific_departure_date"] == "2027-08-01"
            assert hm_req["specific_return_date"] == "2027-08-31"
            assert hm_req["destination_iatas"] == ["ROM"], f"Expected FCO normalized to ROM, got {hm_req['destination_iatas']}"

            # Open heatmap via desktop menu -> switch to Holidays -> verify NO WEEKEND_GETAWAY/BEST_YEAR -> launch PESACH!
            open_desktop_menu(browser)
            browser.real_click("#btn-menu-demand-heatmap", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#demand-heatmap-view')", "heatmap reopened from menu")
            browser.real_click('#dh-mode-tabs [data-dh-mode="holidays"]', after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('.dh-cell-btn[data-dest=\"FCO\"][data-col=\"PESACH\"]'))",
                "PESACH cell visible in holidays mode",
                timeout_ms=8000,
            )
            hol_cols = browser.eval(
                "Array.from(document.querySelectorAll('.dh-cell-btn')).map((b) => b.getAttribute('data-col'))"
            )
            assert "WEEKEND_GETAWAY" not in hol_cols and "BEST_YEAR_MAXIMIZER" not in hol_cols

            reqs_before_hol = len(_search_reqs(browser))
            browser.real_click('.dh-cell-btn[data-dest="FCO"][data-col="PESACH"]', after_ms=180)
            browser.real_click("#dh-btn-search-cell", after_ms=350)
            browser.wait_until(
                f"(window.__masterSearchReqs || []).length === {reqs_before_hol + 1}",
                "heatmap holiday cell launched immediate PESACH search",
                timeout_ms=12000,
            )
            hol_req = _search_reqs(browser)[-1]["body"]
            assert hol_req["date_selection_mode"] == "HOLIDAY_DIRECT_INTENT", hol_req
            assert hol_req["direct_holiday_code"] == "PESACH", hol_req
            assert hol_req["destination_iatas"] == ["ROM"], hol_req

            # Regression: non-workplace holiday (SUMMER_AUGUST) clicked as guest MUST launch SUMMER_AUGUST (NOT BEST_YEAR_MAXIMIZER!)
            open_desktop_menu(browser)
            browser.real_click("#btn-menu-demand-heatmap", after_ms=300)
            browser.wait_until("window.__fvpTest.vis('#demand-heatmap-view')", "heatmap reopened for non-workplace holiday")
            browser.real_click('#dh-mode-tabs [data-dh-mode="holidays"]', after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('.dh-cell-btn[data-dest=\"FCO\"][data-col=\"SUMMER_AUGUST\"]'))",
                "SUMMER_AUGUST cell visible in holidays mode",
                timeout_ms=8000,
            )
            reqs_before_nonwp = len(_search_reqs(browser))
            browser.real_click('.dh-cell-btn[data-dest="FCO"][data-col="SUMMER_AUGUST"]', after_ms=180)
            browser.real_click("#dh-btn-search-cell", after_ms=350)
            browser.wait_until(
                f"(window.__masterSearchReqs || []).length === {reqs_before_nonwp + 1}",
                "heatmap non-workplace holiday cell launched SUMMER_AUGUST search",
                timeout_ms=12000,
            )
            nonwp_req = _search_reqs(browser)[-1]["body"]
            assert nonwp_req["date_selection_mode"] == "HOLIDAY_DIRECT_INTENT", nonwp_req
            assert nonwp_req["direct_holiday_code"] == "SUMMER_AUGUST", (
                f"Non-workplace holiday fell back to {nonwp_req.get('direct_holiday_code')!r} instead of 'SUMMER_AUGUST': {nonwp_req}"
            )

            # Zero-results CDG Aug 2027 shows .empty-demand-context with calm_alternatives
            browser.eval("window.FVP_BRIDGE.runFlexibleMonthSearch('CDG', '2027-08'); true")
            browser.wait_until(
                "window.__fvpTest.vis('.empty-demand-context') && document.querySelectorAll('.empty-calm-alt-btn').length >= 1",
                "zero-result calm alternatives rendered for sold-out HOT CDG",
                timeout_ms=12000,
            )

            # Regression: clicking .award-help-alert-btn opens/prefills alert with match_direction === 'BOTH_DIRECTIONS' (NEVER 'ROUND_TRIP')
            signed_user, _ = env.make_user_client("master.alertprefill@gmail.com", notifications_enabled=True)
            browser.inject_session_cookie(base_url, signed_user)
            browser.reload()
            wait_spa_boot(browser, expected_email="master.alertprefill@gmail.com")
            browser.eval("window.FVP_BRIDGE.runFlexibleMonthSearch('FCO', '2027-08'); true")
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(fco_sel)}))",
                "signed-in FCO HOT card rendered for alert prefill check",
                timeout_ms=12000,
            )
            _trigger_help_strip_on_card(browser, fco_sel)
            browser.real_click(f"{fco_sel} .award-help-alert-btn", after_ms=350)
            browser.wait_until(
                "document.body.classList.contains('m6-dedicated-active') && Boolean(document.querySelector('[data-hunt-dir=\"BOTH_DIRECTIONS\"]'))",
                "Hunter alert form opened from .award-help-alert-btn",
                timeout_ms=10000,
            )
            dir_state = browser.eval(
                """
                (() => {
                  const pills = Array.from(document.querySelectorAll('[data-hunt-dir]'));
                  const checked = pills.filter((b) => b.getAttribute('aria-checked') === 'true').map((b) => b.getAttribute('data-hunt-dir'));
                  return { checked, allValues: pills.map((b) => b.getAttribute('data-hunt-dir')) };
                })()
                """
            )
            assert dir_state["checked"] == ["BOTH_DIRECTIONS"], (
                f"Expected match_direction prefill 'BOTH_DIRECTIONS' (never 'ROUND_TRIP'), got {dir_state}"
            )
            assert "ROUND_TRIP" not in dir_state["checked"], dir_state
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="master_desktop_heatmap_complete")


# ---------------------------------------------------------------------------
# Test 3: Mobile 360x640 & 390x844 — CTA Above Dock, Smart Weekends, Heatmap Cards, Help Strip, Screenshots 06-09
# ---------------------------------------------------------------------------
def test_master_e2e_mobile_360_390_layouts_heatmap_help_strip_and_screenshots_06_to_09() -> None:
    with M7TestEnv() as env:
        _seed_master_demo_env(env)
        base_url, _ = env.start_live_server()

        # Part A: Mobile 360x640 — Flexible Range & Weekends CTA strictly above mobile dock + Screenshot 07
        with ChromeCDPSession(width=360, height=640) as browser:
            browser.set_viewport(360, 640, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)

            browser.real_click("#btn-dw-mode-flexible", after_ms=200)
            browser.eval("window.scrollTo(0, 0); true")
            browser.pump(120)
            _assert_flex_dur_pills_no_clipping(browser, "mobile_360_he")
            geo_flex = browser.eval(
                """
                (() => {
                  const cta = document.getElementById('btn-run-search')?.getBoundingClientRect();
                  const dock = document.getElementById('mobile-thumb-dock')?.getBoundingClientRect();
                  return {
                    ctaBottom: cta ? cta.bottom : 9999,
                    dockTop: dock ? dock.top : 0,
                    overflowX: document.documentElement.scrollWidth - window.innerWidth,
                  };
                })()
                """
            )
            assert geo_flex["ctaBottom"] <= geo_flex["dockTop"] + 1, f"360x640 Flexible CTA below dock: {geo_flex}"
            assert geo_flex["overflowX"] <= 1, geo_flex
            _snap(browser, "07_mobile_360_flexible_range")

            # Verify zero clipping on all 4 .flex-dur-pill chips in EN on 360x640 too, then revert to HE
            toggle_locale_via_ui(browser)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "ltr"
            _assert_flex_dur_pills_no_clipping(browser, "mobile_360_en")
            toggle_locale_via_ui(browser)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "rtl"

            # Also verify Smart Weekends at 360x640 keeps CTA above dock
            browser.real_click("#tab-mode-holiday", after_ms=180)
            browser.real_click("#btn-smart-weekends", after_ms=180)
            browser.eval("window.scrollTo(0, 0); true")
            geo_wk = browser.eval(
                """
                (() => {
                  const cta = document.getElementById('btn-run-search')?.getBoundingClientRect();
                  const dock = document.getElementById('mobile-thumb-dock')?.getBoundingClientRect();
                  return {
                    ctaBottom: cta ? cta.bottom : 9999,
                    dockTop: dock ? dock.top : 0,
                    overflowX: document.documentElement.scrollWidth - window.innerWidth,
                  };
                })()
                """
            )
            assert geo_wk["ctaBottom"] <= geo_wk["dockTop"] + 1, f"360x640 Weekends CTA below dock: {geo_wk}"
            assert geo_wk["overflowX"] <= 1, geo_wk
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="master_mobile_360")

        # Part B: Mobile 390x844 — Smart Weekends (06), Heatmap Cards (08), Hot Card + Help Strip (09)
        with ChromeCDPSession(width=390, height=844) as browser:
            browser.set_viewport(390, 844, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)

            # Screenshot 06: Mobile 390 Smart Weekends
            browser.real_click("#tab-mode-holiday", after_ms=200)
            browser.real_click("#btn-smart-weekends", after_ms=200)
            _assert_no_overflow(browser, "mobile_390_smart_weekends")
            _snap(browser, "06_mobile_390_smart_weekends")

            # Screenshot 08: Mobile 390 Demand Heatmap Cards via More Sheet
            open_mobile_more_sheet(browser)
            browser.wait_until("window.__fvpTest.vis('#btn-mobile-more-demand-heatmap')", "mobile heatmap menu item")
            browser.real_click("#btn-mobile-more-demand-heatmap", after_ms=350)
            browser.wait_until(
                "window.__fvpTest.vis('#demand-heatmap-view') && window.__fvpTest.vis('.dh-mobile-col-strip')",
                "mobile demand heatmap cards visible",
                timeout_ms=10000,
            )
            # Pick 2027-08 month pill in the mobile strip (hard assert, no silent if!)
            aug_pill = '.dh-mobile-col-strip [data-dh-mobile-col="2027-08"]'
            assert browser.eval(f"Boolean(document.querySelector({json.dumps(aug_pill)}))") is True, (
                f"Expected mobile month pill {aug_pill} in .dh-mobile-col-strip"
            )
            browser.real_click(aug_pill, after_ms=250)
            strip_check = browser.eval(
                f"""
                (() => {{
                  const strip = document.querySelector('.dh-mobile-col-strip');
                  const pill = document.querySelector({json.dumps(aug_pill)});
                  const list = document.querySelector('.dh-mobile-dest-list');
                  const sr = strip ? strip.getBoundingClientRect() : null;
                  const pr = pill ? pill.getBoundingClientRect() : null;
                  return {{
                    active: Boolean(pill && (pill.classList.contains('active') || pill.getAttribute('aria-pressed') === 'true' || pill.getAttribute('aria-selected') === 'true')),
                    pillLeft: pr ? pr.left : -9999,
                    pillRight: pr ? pr.right : 9999,
                    stripLeft: sr ? sr.left : 0,
                    stripRight: sr ? sr.right : 0,
                    listText: list ? (list.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                  }};
                }})()
                """
            )
            assert strip_check["active"] is True, f"2027-08 mobile pill not active: {strip_check}"
            assert (
                strip_check["pillLeft"] >= strip_check["stripLeft"] - 2
                and strip_check["pillRight"] <= strip_check["stripRight"] + 2
            ), f"Active 2027-08 pill is scrolled outside visible .dh-mobile-col-strip bounds: {strip_check}"
            assert "🔥 לוהט" in strip_check["listText"], f"Expected '🔥 לוהט' on 2027-08 mobile cards: {strip_check['listText'][:300]}"
            _assert_no_overflow(browser, "mobile_390_demand_heatmap_cards")
            _snap(browser, "08_mobile_390_demand_heatmap_cards")

            # Launch FCO Aug 2027 from mobile heatmap -> hard assert HOT chip + HOT help strip reason -> Screenshot 09
            browser.real_click('.dh-mobile-dest-list [data-dest="FCO"]', after_ms=220)
            browser.wait_until("window.__fvpTest.vis('#dh-cell-action-panel')", "mobile cell action panel open")
            browser.real_click("#dh-btn-search-cell", after_ms=400)
            fco_sel = '#proposals-container .proposal-card[data-destination-iata="FCO"]'
            browser.wait_until(
                f"Boolean(document.querySelector({json.dumps(fco_sel)}))",
                "mobile FCO HOT card rendered after heatmap launch",
                timeout_ms=12000,
            )
            _trigger_help_strip_on_card(browser, fco_sel)
            mob_hot = browser.eval(
                f"""
                (() => {{
                  const card = document.querySelector({json.dumps(fco_sel)});
                  const chip = card ? card.querySelector('.card-demand-chip') : null;
                  const hotLi = card ? card.querySelector('details.award-help-strip li.award-help-reason-hot') : null;
                  return {{
                    tier: card ? card.getAttribute('data-demand-tier') : '',
                    chipVis: Boolean(chip && window.__fvpTest.vis(chip)),
                    chipText: chip ? (chip.textContent || '').trim() : '',
                    hotLiVis: Boolean(hotLi && window.__fvpTest.vis(hotLi)),
                    hotLiText: hotLi ? (hotLi.textContent || '').trim() : '',
                  }};
                }})()
                """
            )
            assert mob_hot["tier"] == "HOT", mob_hot
            assert mob_hot["chipVis"] is True and "ביקוש גבוה" in mob_hot["chipText"], mob_hot
            assert mob_hot["hotLiVis"] is True and "ביקוש שיא" in mob_hot["hotLiText"], mob_hot
            browser.eval(f"document.querySelector({json.dumps(fco_sel)})?.scrollIntoView({{block:'start'}}); true")
            browser.pump(180)
            _assert_no_overflow(browser, "mobile_390_hot_card_help_strip")
            _snap(browser, "09_mobile_390_hot_card_help_strip")

            # Verify EN LTR toggle cleanly on mobile
            toggle_locale_via_ui(browser)
            assert browser.eval("document.documentElement.getAttribute('dir')") == "ltr"
            _assert_no_overflow(browser, "mobile_390_en_ltr")
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", context="master_mobile_390")


# ---------------------------------------------------------------------------
# Test 4: Pure pytest AST Guard (Preserves Exact 400 Legacy run_e2e.py Count)
# ---------------------------------------------------------------------------
def test_master_e2e_pure_pytest_ast_guard_zero_unittest_testcases() -> None:
    tree = ast.parse(THIS_FILE.read_text(encoding="utf-8"), filename=str(THIS_FILE))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                assert "TestCase" not in ast.unparse(base), (
                    f"{THIS_FILE.name} must not define unittest.TestCase subclass {node.name}"
                )
        if isinstance(node, ast.FunctionDef) and node.name == "load_tests":
            raise AssertionError(f"{THIS_FILE.name} must not define load_tests")

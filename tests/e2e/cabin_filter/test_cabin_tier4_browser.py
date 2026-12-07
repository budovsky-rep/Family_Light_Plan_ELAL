"""Tier 4 Browser E2E Tests for Stage 2 (Feature 2: Bonus Cabin Filter & Grouping).

Pure `pytest` functions only (ZERO `unittest.TestCase` classes). Uses `M7TestEnv`
and `ChromeCDPSession` via headless Chrome CDP with zero external network traffic.
"""

from __future__ import annotations

import json
import re

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    ChromeCDPSession,
    M7TestEnv,
)
from tests.e2e.prod_improvements.helpers import (
    cdp_settle_and_assert_clean,
    open_booking_modal,
    run_specific_search_in_browser,
    toggle_locale_via_ui,
    wait_spa_boot,
)
from tests.test_elal_tuesday_deal import FIXTURE_24_11_2026_TEXT

_HEBREW_RE = re.compile(r"[\u0590-\u05ff]")
_THREE_UPPER_RE = re.compile(r"\b[A-Z]{3}\b")


def _install_search_payload_spy(browser: ChromeCDPSession) -> None:
    browser.eval(
        """
        (() => {
          window.__cabinSpyPayloads = [];
          const origFetch = window.fetch;
          window.fetch = function(input, init) {
            try {
              const url = typeof input === 'string' ? input : (input && input.url) || '';
              if (url.includes('/api/v1/vacations/search') && init && typeof init.body === 'string') {
                window.__cabinSpyPayloads.push(JSON.parse(init.body));
              }
            } catch (_e) {}
            return origFetch.apply(this, arguments);
          };
        })()
        """
    )


def _open_filters_drawer(browser: ChromeCDPSession) -> None:
    is_open = browser.eval(
        "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)"
    )
    if not is_open:
        browser.real_click("#btn-toggle-search-filters", after_ms=260)
    browser.wait_until(
        "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)",
        "search-secondary-drawer open",
        timeout_ms=8000,
    )


def _assert_pass_facts_single_row(browser: ChromeCDPSession, width: int) -> None:
    browser.set_viewport(width, 900, mobile=False, dpr=1)
    browser.pump(250)
    info = browser.eval(
        """
        (() => {
          const strip = document.querySelector('#proposals-container .proposal-card .pass-facts-strip');
          if (!strip) return { found: false };
          const children = Array.from(strip.children).filter((el) => {
            const st = getComputedStyle(el);
            return st.display !== 'none' && el.getBoundingClientRect().width > 0;
          });
          const tops = children.map((el) => Math.round(el.getBoundingClientRect().top));
          const bottoms = children.map((el) => Math.round(el.getBoundingClientRect().bottom));
          return {
            found: true,
            count: children.length,
            topSpread: tops.length ? Math.max(...tops) - Math.min(...tops) : 0,
            bottomSpread: bottoms.length ? Math.max(...bottoms) - Math.min(...bottoms) : 0,
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          };
        })()
        """
    )
    assert info["found"] is True, f"Missing .pass-facts-strip at width {width}"
    assert info["count"] >= 1, f"Empty .pass-facts-strip at width {width}"
    assert info["topSpread"] <= 2 and info["bottomSpread"] <= 2, (
        f".pass-facts-strip wrapped at width {width}: {info}"
    )
    assert info["overflow"] <= 0, f"Horizontal overflow at width {width}: {info}"


def test_t4_cabin_filter_selection_chip_geometry_modal_and_clear() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_biz=1,
                in_biz=1,
                client=guest,
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_payload_spy(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            # Unfiltered search must NOT send preferred_cabins and must NOT show .results-filter-chip
            initial_state = browser.eval(
                """
                (() => ({
                  payloads: window.__cabinSpyPayloads || [],
                  hasFilterChip: Boolean(document.querySelector('.results-filter-chip')),
                  badgeHidden: Boolean(document.getElementById('search-filters-active-badge')?.hidden),
                  summaryText: (document.getElementById('search-filters-summary-text')?.textContent || '').trim(),
                }))()
                """
            )
            assert initial_state["hasFilterChip"] is False
            assert initial_state["payloads"], "Expected at least one captured search payload"
            assert "preferred_cabins" not in initial_state["payloads"][-1]

            # Open drawer, select Business, and trigger manual search via #btn-run-search
            prev_count = len(initial_state["payloads"])
            _open_filters_drawer(browser)
            browser.real_click("#cabin-filter-selector [data-cabin='BUSINESS']", after_ms=220)
            browser.real_click("#btn-run-search", after_ms=400)
            browser.wait_until(
                f"(window.__cabinSpyPayloads || []).length > {prev_count} && Boolean(document.querySelector('.results-filter-chip'))",
                "Business search completed and .results-filter-chip rendered",
                timeout_ms=12000,
            )

            # Verify payload, closed-drawer summary, badge +1, brass chip, and status bar
            biz_state = browser.eval(
                """
                (() => {
                  const chip = document.querySelector('#proposals-container .proposal-card .card-cabin-chip[data-cabin="BUSINESS"]');
                  const chipStyle = chip ? getComputedStyle(chip) : null;
                  return {
                    lastPayload: (window.__cabinSpyPayloads || []).slice(-1)[0] || null,
                    summaryText: (document.getElementById('search-filters-summary-text')?.textContent || '').trim(),
                    badgeHidden: Boolean(document.getElementById('search-filters-active-badge')?.hidden),
                    badgeText: (document.getElementById('search-filters-active-badge')?.textContent || '').trim(),
                    filterChipText: (document.querySelector('.results-filter-chip')?.textContent || '').trim(),
                    chipText: chip ? chip.textContent.trim() : '',
                    chipBg: chipStyle ? chipStyle.backgroundColor : '',
                    chipColor: chipStyle ? chipStyle.color : '',
                  };
                })()
                """
            )
            assert biz_state["lastPayload"]["preferred_cabins"] == ["BUSINESS"]
            assert "עסקים" in biz_state["summaryText"]
            assert "(אופציונלי)" not in biz_state["summaryText"]
            assert biz_state["badgeHidden"] is False
            assert int(biz_state["badgeText"]) >= 1
            assert "מחלקה: עסקים" in biz_state["filterChipText"]
            assert "הצגת כל המחלקות" in biz_state["filterChipText"]
            assert biz_state["chipText"] == "עסקים"
            # --brass-matmid (#C67A12) == rgb(198, 122, 18)
            assert biz_state["chipBg"] == "rgb(198, 122, 18)", f"Unexpected brass bg: {biz_state['chipBg']}"

            # Close drawer (if still open) & verify .pass-facts-strip stays single-row across 900, 1024, 1180px
            if browser.eval(
                "Boolean(document.getElementById('search-secondary-drawer') && !document.getElementById('search-secondary-drawer').hidden)"
            ):
                browser.real_click("#btn-toggle-search-filters", after_ms=220)
            for w in (900, 1024, 1180):
                _assert_pass_facts_single_row(browser, w)

            # Open booking modal and verify .handoff-slip-cabin shows Business
            browser.set_viewport(1440, 900, mobile=False, dpr=1)
            browser.pump(200)
            open_booking_modal(browser)
            modal_cabin = browser.eval(
                "(document.querySelector('#booking-handoff-cheatsheet .handoff-slip-cabin')?.textContent || '').trim()"
            )
            assert modal_cabin == "עסקים", f"Expected Business in handoff modal, got {modal_cabin!r}"
            browser.real_click("#btn-close-booking-handoff", after_ms=220)

            # Clear via .results-filter-chip #btn-clear-cabin-filter
            prev_count2 = browser.eval("(window.__cabinSpyPayloads || []).length")
            browser.real_click("#btn-clear-cabin-filter", after_ms=400)
            browser.wait_until(
                f"(window.__cabinSpyPayloads || []).length > {prev_count2} && !document.querySelector('.results-filter-chip')",
                "Cabin filter cleared and unfiltered search completed",
                timeout_ms=12000,
            )
            cleared = browser.eval(
                """
                (() => ({
                  lastPayload: (window.__cabinSpyPayloads || []).slice(-1)[0] || null,
                  summaryText: (document.getElementById('search-filters-summary-text')?.textContent || '').trim(),
                }))()
                """
            )
            assert "preferred_cabins" not in cleared["lastPayload"]
            assert "(אופציונלי)" in cleared["summaryText"]
            cdp_settle_and_assert_clean(browser)


def test_t4_cabin_filtered_empty_state_and_restore() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        # Economy-only flights -> filtering Business produces cabin-filtered empty state
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_biz=0,
                in_biz=0,
                client=guest,
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            assert browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length") >= 1

            _open_filters_drawer(browser)
            browser.real_click("#cabin-filter-selector [data-cabin='BUSINESS']", after_ms=220)
            browser.real_click("#btn-run-search", after_ms=400)
            browser.wait_until(
                "Boolean(document.getElementById('btn-empty-show-all-cabins'))",
                "Cabin-filtered empty state with #btn-empty-show-all-cabins",
                timeout_ms=12000,
            )

            empty_info = browser.eval(
                """
                (() => ({
                  headline: (document.querySelector('.awaiting-flights-headline')?.textContent || '').trim(),
                  sub: (document.querySelector('.awaiting-flights-sub')?.textContent || '').trim(),
                  btnText: (document.getElementById('btn-empty-show-all-cabins')?.textContent || '').trim(),
                }))()
                """
            )
            assert empty_info["headline"] == "אין מושבי בונוס במחלקות שנבחרו"
            assert "עסקים" in empty_info["sub"]
            assert empty_info["btnText"] == "הצגת כל המחלקות"

            browser.real_click("#btn-empty-show-all-cabins", after_ms=400)
            browser.wait_until(
                "document.querySelectorAll('#proposals-container .proposal-card').length >= 1 && !document.getElementById('btn-empty-show-all-cabins')",
                "Proposals restored after clicking #btn-empty-show-all-cabins",
                timeout_ms=12000,
            )
            cdp_settle_and_assert_clean(browser)


def test_t4_two_way_first_grouping_mixed_and_one_way_only_divider() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        # Mixed stream: FCO (2-way) + ATH (outbound-only 1-way)
        flights = [
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats="2+"),
            env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats="2+"),
            env.flight_row("ATH", CLEAN_DEP, "OUTBOUND", economy_seats="2+"),
        ]
        assert (
            env.sync_flights(
                flights,
                destinations=["FCO", "ATH"],
                start_date=CLEAN_DEP,
                end_date=CLEAN_RET,
                client=guest,
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE")
            browser.wait_until(
                "Boolean(document.querySelector('.results-group-divider[data-results-divider=\"oneway\"]'))",
                "Mixed two-way + one-way divider rendered",
                timeout_ms=12000,
            )

            order_info = browser.eval(
                """
                (() => {
                  const nodes = Array.from(document.querySelectorAll('#proposals-container > .proposal-card, #proposals-container > .results-group-divider'));
                  return nodes.map((el) => {
                    if (el.classList.contains('results-group-divider')) {
                      return {
                        kind: 'divider',
                        type: el.getAttribute('data-results-divider'),
                        title: (el.querySelector('.results-group-divider-title')?.textContent || '').trim(),
                        sub: (el.querySelector('.results-group-divider-sub')?.textContent || '').trim(),
                      };
                    }
                    return {
                      kind: 'card',
                      dest: el.getAttribute('data-destination-iata'),
                      dirs: el.getAttribute('data-bonus-directions'),
                    };
                  });
                })()
                """
            )
            div_idx = next(i for i, item in enumerate(order_info) if item["kind"] == "divider")
            before = [x for x in order_info[:div_idx] if x["kind"] == "card"]
            after = [x for x in order_info[div_idx + 1 :] if x["kind"] == "card"]
            assert len(before) >= 1 and all(c["dirs"] == "both" for c in before), f"Expected 2-way cards before divider: {order_info}"
            assert len(after) >= 1 and all(c["dirs"] != "both" for c in after), f"Expected 1-way cards after divider: {order_info}"
            assert order_info[div_idx]["title"] == "בונוס בכיוון אחד בלבד"
            assert "מושב בונוס רק בהלוך או רק בחזור" in order_info[div_idx]["sub"]

            # Now restrict search to ATH only (0 two-way proposals -> top notice divider)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ATH")
            browser.wait_until(
                "Boolean(document.querySelector('.results-group-divider.is-top-notice[data-results-divider=\"oneway-only\"]'))",
                "Zero two-way top notice rendered",
                timeout_ms=12000,
            )
            top_notice = browser.eval(
                """
                (() => {
                  const nodes = Array.from(document.querySelectorAll('#proposals-container > .proposal-card, #proposals-container > .results-group-divider'));
                  return {
                    firstKind: nodes[0]?.classList.contains('results-group-divider') ? 'divider' : 'card',
                    title: (document.querySelector('.results-group-divider.is-top-notice .results-group-divider-title')?.textContent || '').trim(),
                  };
                })()
                """
            )
            assert top_notice["firstKind"] == "divider"
            assert top_notice["title"] == "לא נמצא בונוס בשני הכיוונים. אלה הטיסות עם בונוס בכיוון אחד:"
            cdp_settle_and_assert_clean(browser)


def test_t4_cabin_filter_locale_switch_and_mobile_360_deferred_apply() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        flights = [
            env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats="2+", business_seats=1),
            env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats="2+", business_seats=1),
            env.flight_row("ATH", CLEAN_DEP, "OUTBOUND", economy_seats="2+", business_seats=1),
        ]
        assert (
            env.sync_flights(
                flights,
                destinations=["FCO", "ATH"],
                start_date=CLEAN_DEP,
                end_date=CLEAN_RET,
                client=guest,
            ).status_code
            == 200
        )
        base_url, _ = env.start_live_server()

        # 1. Desktop locale HE -> EN switch preserves cabin filter, zero Hebrew, zero 3-letter caps on fronts
        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE")
            _open_filters_drawer(browser)
            browser.real_click("#cabin-filter-selector [data-cabin='BUSINESS']", after_ms=220)
            browser.real_click("#btn-run-search", after_ms=400)
            browser.wait_until(
                "Boolean(document.querySelector('.results-filter-chip')) && Boolean(document.querySelector('.results-group-divider'))",
                "Business filtered mixed results ready",
                timeout_ms=12000,
            )

            toggle_locale_via_ui(browser)
            en_snap = browser.eval(
                """
                (() => ({
                  summaryText: (document.getElementById('search-filters-summary-text')?.textContent || '').trim(),
                  filterChipText: (document.querySelector('.results-filter-chip')?.textContent || '').trim(),
                  dividerText: (document.querySelector('.results-group-divider')?.textContent || '').trim(),
                  chipTexts: Array.from(document.querySelectorAll('#proposals-container .card-cabin-chip')).map((el) => el.textContent.trim()),
                  frontTexts: Array.from(document.querySelectorAll('#proposals-container .proposal-pass-main')).map((el) => {
                    const clone = el.cloneNode(true);
                    clone.querySelectorAll('.bf-details-drawer, .kpi-tooltip').forEach((n) => n.remove());
                    return clone.textContent || '';
                  }),
                }))()
                """
            )
            assert "More Filters · Business" in en_snap["summaryText"]
            assert "Cabin: Business" in en_snap["filterChipText"]
            assert "Show all cabins" in en_snap["filterChipText"]
            assert "Bonus in one direction only" in en_snap["dividerText"]
            assert en_snap["chipTexts"] and all(t == "Business" for t in en_snap["chipTexts"])
            for field in (en_snap["summaryText"], en_snap["filterChipText"], en_snap["dividerText"]):
                assert not _HEBREW_RE.search(field), f"Hebrew leaked in EN UI: {field!r}"
            for ft in en_snap["frontTexts"]:
                assert not _HEBREW_RE.search(ft), f"Hebrew leaked in EN card front: {ft!r}"
                assert not _THREE_UPPER_RE.search(ft), f"3-letter uppercase token leaked in EN card front: {ft!r}"
            cdp_settle_and_assert_clean(browser, expected_dir="ltr")

        # 2. Mobile 360x800: zero horizontal overflow + deferred apply until #btn-apply-search-filters
        with ChromeCDPSession(width=360, height=800) as browser:
            browser.set_viewport(360, 800, mobile=True, dpr=2)
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            _install_search_payload_spy(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE")
            browser.real_click("#btn-mobile-dock-search", after_ms=260)

            _open_filters_drawer(browser)
            before_clicks = browser.eval("(window.__cabinSpyPayloads || []).length")
            browser.real_click("#cabin-filter-selector [data-cabin='BUSINESS']", after_ms=450)
            mid = browser.eval(
                """
                (() => ({
                  searchCount: (window.__cabinSpyPayloads || []).length,
                  hasFilterChip: Boolean(document.querySelector('.results-filter-chip')),
                  pillActive: Boolean(document.querySelector('#cabin-filter-selector [data-cabin="BUSINESS"]')?.classList.contains('active')),
                }))()
                """
            )
            assert mid["pillActive"] is True
            assert mid["searchCount"] == before_clicks, "Mobile cabin pill click MUST NOT auto-search before Apply!"
            assert mid["hasFilterChip"] is False, ".results-filter-chip must reflect executed search, not unapplied mobile draft!"

            # Click #btn-apply-search-filters -> executes search and switches to results
            browser.real_click("#btn-apply-search-filters", after_ms=450)
            browser.wait_until(
                f"(window.__cabinSpyPayloads || []).length > {before_clicks} && Boolean(document.querySelector('.results-filter-chip'))",
                "Mobile apply executed Business search and rendered .results-filter-chip",
                timeout_ms=12000,
            )
            mobile_metrics = browser.eval(
                """
                (() => ({
                  scrollWidth: document.documentElement.scrollWidth,
                  clientWidth: document.documentElement.clientWidth,
                  hasDivider: Boolean(document.querySelector('.results-group-divider')),
                }))()
                """
            )
            assert mobile_metrics["hasDivider"] is True
            assert mobile_metrics["scrollWidth"] <= mobile_metrics["clientWidth"], (
                f"Mobile 360x800 horizontal overflow: {mobile_metrics}"
            )
            cdp_settle_and_assert_clean(browser)


def test_t4_deviation_29_business_alert_and_tuesday_deal_reset() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert (
            env.sync_roundtrip(
                "FCO",
                CLEAN_DEP,
                CLEAN_RET,
                out_econ="2+",
                in_econ="2+",
                out_biz=1,
                in_biz=1,
                client=guest,
            ).status_code
            == 200
        )
        # Seed WAW Economy round-trip in 2026-12-20..2026-12-31 (6 nights) so Step B renders live Economy results & .results-filter-chip
        assert (
            env.sync_roundtrip(
                "WAW",
                "2026-12-21",
                "2026-12-27",
                out_econ="2+",
                in_econ="2+",
                out_biz=0,
                in_biz=0,
                client=guest,
            ).status_code
            == 200
        )
        # Seed Tuesday deal (includes Rome / FCO in FIXTURE_24_11_2026_TEXT)
        tue_resp = guest.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
        )
        assert tue_resp.status_code == 200

        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            # Monday 22:30 UTC == Tuesday 00:30 IST so Tuesday deal strip is active
            browser.navigate(f"{base_url}/?as_of=2026-11-23T22:30:00Z")
            wait_spa_boot(browser)
            _install_search_payload_spy(browser)

            # Sign in via test-login in browser session and create a Business alert on FCO
            created_alert_id = browser.eval(
                f"""
                (async () => {{
                  const lr = await fetch('/api/v1/auth/test-login', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{ email: 'dev29@gmail.com', display_name: 'Dev29 User' }})
                  }});
                  if (!lr.ok) return 'LOGIN_FAIL:' + lr.status;
                  const sr = await fetch('/api/v1/auth/session');
                  const sess = await sr.json();
                  const ar = await fetch('/api/v1/alerts', {{
                    method: 'POST',
                    headers: {{
                      'Content-Type': 'application/json',
                      'X-CSRF-Token': sess.csrf_token
                    }},
                    body: JSON.stringify({{
                      alert_name: 'Rome Business Alert',
                      destination_iatas: ['FCO'],
                      date_selection_mode: 'SPECIFIC_DATES',
                      window_start_date: '{CLEAN_DEP}',
                      window_end_date: '{CLEAN_RET}',
                      min_trip_nights: 4,
                      max_trip_nights: 8,
                      required_seats: 1,
                      preferred_cabins: ['BUSINESS'],
                      match_direction: 'BOTH_DIRECTIONS',
                      notify_email: false
                    }})
                  }});
                  const body = await ar.json();
                  const aid = (body && body.item && body.item.id) || (body && body.alert && body.alert.id) || (body && body.id);
                  return ar.ok && aid ? aid : ('ALERT_FAIL:' + ar.status + ':' + JSON.stringify(body));
                }})()
                """
            )
            assert created_alert_id and not str(created_alert_id).startswith(("LOGIN_FAIL", "ALERT_FAIL")), (
                f"Failed creating Business alert: {created_alert_id}"
            )

            # Reload so SPA boots authenticated with alerts loaded
            browser.navigate(f"{base_url}/?as_of=2026-11-23T22:30:00Z")
            wait_spa_boot(browser)
            _install_search_payload_spy(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            # Step A: User manually sets Economy filter and runs search
            _open_filters_drawer(browser)
            browser.real_click("#cabin-filter-selector [data-cabin='ECONOMY']", after_ms=220)
            browser.real_click("#btn-run-search", after_ms=400)
            browser.wait_until(
                "Boolean(document.querySelector('.results-filter-chip'))",
                "Economy filter active",
                timeout_ms=12000,
            )
            assert "תיירים" in browser.eval("(document.querySelector('.results-filter-chip')?.textContent || '')")

            # Open Alerts workspace and click 'Show in search' (.m6-match-view-search) on the Business alert
            browser.eval("window.FVP_M6 && window.FVP_M6.openHunterView && window.FVP_M6.openHunterView()")
            browser.wait_until(
                f"Boolean(document.querySelector('.m6-match-view-search[data-alert-id={json.dumps(created_alert_id)}]'))",
                "Business alert match 'Show in search' button visible",
                timeout_ms=15000,
            )
            prev_n = browser.eval("(window.__cabinSpyPayloads || []).length")
            browser.real_click(
                f".m6-match-view-search[data-alert-id='{created_alert_id}']",
                after_ms=450,
            )
            browser.wait_until(
                f"(window.__cabinSpyPayloads || []).length > {prev_n}",
                "Show in search from Business alert triggered search",
                timeout_ms=12000,
            )
            after_alert = browser.eval(
                """
                (() => ({
                  lastPayload: (window.__cabinSpyPayloads || []).slice(-1)[0] || null,
                  filterChipText: (document.querySelector('.results-filter-chip')?.textContent || '').trim(),
                }))()
                """
            )
            assert after_alert["lastPayload"]["preferred_cabins"] == ["BUSINESS"], (
                f"Deviation 29 failed: expected Business override, got {after_alert}"
            )
            assert "מחלקה: עסקים" in after_alert["filterChipText"]

            # Step B: With Business filter still active, click first Tuesday deal city (WAW, ECONOMY)
            # -> replaces Business filter with Economy + FLEXIBLE_RANGE over deal period!
            browser.wait_until(
                "document.getElementById('tuesday-deal-strip')?.getAttribute('data-tuesday-state') === 'active'",
                "Tuesday deal strip active",
                timeout_ms=12000,
            )
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && Boolean(document.querySelector('#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]'))",
                "Tuesday deal city chip visible",
                timeout_ms=10000,
            )
            prev_n2 = browser.eval("(window.__cabinSpyPayloads || []).length")
            browser.real_click("#tuesday-deal-modal .tuesday-dest-chip[data-tuesday-iata]", after_ms=450)
            browser.wait_until(
                f"(window.__cabinSpyPayloads || []).length > {prev_n2} "
                "&& Boolean(document.querySelector('.results-filter-chip')) "
                "&& (document.querySelector('.results-filter-chip')?.textContent || '').includes('תיירים')",
                "Tuesday deal Economy city click executed FLEXIBLE_RANGE search with Economy filter chip",
                timeout_ms=12000,
            )
            after_tuesday = browser.eval(
                """
                (() => ({
                  lastPayload: (window.__cabinSpyPayloads || []).slice(-1)[0] || null,
                  hasFilterChip: Boolean(document.querySelector('.results-filter-chip')),
                  filterChipText: (document.querySelector('.results-filter-chip')?.textContent || '').trim(),
                  summaryText: (document.getElementById('search-filters-summary-text')?.textContent || '').trim(),
                }))()
                """
            )
            assert after_tuesday["lastPayload"]["preferred_cabins"] == ["ECONOMY"], (
                f"Tuesday deal Economy chip did not replace Business filter with ECONOMY: {after_tuesday}"
            )
            assert after_tuesday["lastPayload"]["date_window_mode"] == "FLEXIBLE_RANGE", (
                f"Tuesday deal chip did not trigger FLEXIBLE_RANGE: {after_tuesday}"
            )
            assert after_tuesday["hasFilterChip"] is True
            assert "מחלקה: תיירים" in after_tuesday["filterChipText"]
            assert "תיירים" in after_tuesday["summaryText"]
            assert "עסקים" not in after_tuesday["summaryText"]
            cdp_settle_and_assert_clean(browser)

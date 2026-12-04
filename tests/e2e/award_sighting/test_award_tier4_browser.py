"""Tier 4 Browser E2E Tests for Stage 1 (Feature 4: `Award available`).

Pure `pytest` functions only (ZERO `unittest.TestCase` classes). Uses the
read-only `M7TestEnv` + `ChromeCDPSession` harness from
`tests/e2e/m7_upgrade/harness.py` and `assert_booking_modal_geometry` from
`tests/e2e/prod_improvements/helpers.py`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    ChromeCDPSession,
    M7TestEnv,
)
from tests.e2e.prod_improvements.helpers import (
    assert_booking_modal_geometry,
    cdp_settle_and_assert_clean,
    open_booking_modal,
    run_specific_search_in_browser,
    toggle_locale_via_ui,
    wait_spa_boot,
)

_HEBREW_RE = re.compile(r"[\u0590-\u05ff]")
_THREE_UPPER_RE = re.compile(r"\b[A-Z]{3}\b")
_FORBIDDEN_RUNTIME_TOKENS = (
    "מחיר",
    "price",
    "מזומן",
    "תעריפי ייחוס",
    "נקודות מתמיד",
    "matmid points",
    "הערכת",
    "נקודות:",
    "$",
    "¢",
)
_CABIN_LABELS = ("ECONOMY", "PREMIUM", "BUSINESS", "תיירים", "פרימיום", "עסקים")


def _seed_two_destinations(env: M7TestEnv) -> None:
    guest = env.make_guest_client()
    env.clear_all_bonus_rows()
    assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
    assert env.sync_roundtrip("ATH", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200


def _stub_rect(browser: ChromeCDPSession, card_index: int = 0) -> dict[str, float]:
    rect = browser.eval(
        f"""
        (() => {{
          const cards = document.querySelectorAll('#proposals-container .proposal-card');
          const card = cards[{card_index}];
          const stub = card ? card.querySelector('.proposal-pass-stub') : null;
          if (!card || !stub) return null;
          const r = stub.getBoundingClientRect();
          const cr = card.getBoundingClientRect();
          return {{
            docTop: Math.round((r.top + window.scrollY) * 100) / 100,
            docLeft: Math.round((r.left + window.scrollX) * 100) / 100,
            relTop: Math.round((r.top - cr.top) * 100) / 100,
            width: Math.round(r.width * 100) / 100,
            height: Math.round(r.height * 100) / 100,
          }};
        }})()
        """
    )
    assert isinstance(rect, dict), f"Could not measure .proposal-pass-stub on card {card_index}"
    return rect


def test_t4_modal_step2_comparison_figure_balance_note_and_geometry_mobile_desktop() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            open_booking_modal(browser)

            audit: dict[str, Any] = browser.eval(
                """
                (() => {
                  const modal = document.querySelector('#booking-handoff-modal');
                  const steps = Array.from(modal.querySelectorAll('.handoff-step'));
                  const step2 = steps[1] || null;
                  const step3 = steps[2] || null;
                  const fig = step2 ? step2.querySelector('.award-tag-figure') : null;
                  const bonusCell = fig ? fig.querySelector('.award-tag-cell.is-bonus') : null;
                  const dynCell = fig ? fig.querySelector('.award-tag-cell.is-dynamic') : null;
                  const pill = bonusCell ? bonusCell.querySelector('.award-tag-pill') : null;
                  const balNote = step2 ? step2.querySelector('.handoff-balance-note') : null;
                  const firstWarning = modal.querySelector('.handoff-warning-callout');
                  const forbiddenInteractive = [
                    ...(fig ? Array.from(fig.querySelectorAll('button, a, input')) : []),
                    ...(balNote ? Array.from(balNote.querySelectorAll('button, a, input')) : []),
                  ].length;
                  return {
                    stepCount: steps.length,
                    hasFigureInStep2: Boolean(fig),
                    hasBonusCell: Boolean(bonusCell),
                    hasDynamicCell: Boolean(dynCell),
                    dynHasPill: Boolean(dynCell && dynCell.querySelector('.award-tag-pill')),
                    dynBorderStyle: dynCell ? getComputedStyle(dynCell).borderTopStyle : '',
                    pillText: pill ? (pill.textContent || '').trim() : '',
                    pillDir: pill ? pill.getAttribute('dir') : '',
                    figureText: fig ? (fig.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    bonusCellText: bonusCell ? (bonusCell.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    dynCellText: dynCell ? (dynCell.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    hasBalanceNoteInStep2: Boolean(balNote),
                    balanceNoteText: balNote ? (balNote.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    balanceNoteHasWarningClass: Boolean(balNote && balNote.classList.contains('handoff-warning-callout')),
                    firstWarningInStep3: Boolean(firstWarning && step3 && step3.contains(firstWarning)),
                    step2DescText: step2 ? (step2.querySelector('.handoff-step-desc')?.textContent || '').trim() : '',
                    forbiddenInteractive,
                  };
                })()
                """
            )
            assert audit["stepCount"] == 3
            assert audit["hasFigureInStep2"] is True
            assert audit["hasBonusCell"] is True and audit["hasDynamicCell"] is True
            assert audit["dynHasPill"] is False
            assert audit["dynBorderStyle"] == "dashed"
            assert audit["pillText"] == "Award available"
            assert audit["pillDir"] == "ltr"
            assert audit["forbiddenInteractive"] == 0

            # v3 override: zero estimated points numbers and zero cabin names inside .award-tag-figure
            assert not re.search(r"\d", audit["bonusCellText"]), (
                f"Bonus cell must not display estimated points numbers: {audit['bonusCellText']!r}"
            )
            assert not re.search(r"\d", audit["dynCellText"]), (
                f"Dynamic cell must not display numbers: {audit['dynCellText']!r}"
            )
            for cabin_tok in _CABIN_LABELS:
                assert cabin_tok not in audit["figureText"].upper() and cabin_tok not in audit["figureText"], (
                    f"Cabin name {cabin_tok!r} must not appear in .award-tag-figure: {audit['figureText']!r}"
                )

            # Fixed balance note in Step 2; .handoff-warning-callout still resolves to Step 3
            assert audit["hasBalanceNoteInStep2"] is True
            assert audit["balanceNoteHasWarningClass"] is False
            assert audit["firstWarningInStep3"] is True, (
                "document.querySelector('.handoff-warning-callout') MUST still resolve inside Step 3"
            )
            assert "לכיוון אחד לנוסע" in audit["balanceNoteText"]
            assert "Award available" in audit["balanceNoteText"]
            assert "מחיר" not in audit["step2DescText"]

            # Geometry checks across desktop 1440x900, mobile 390x844, and mobile 360x800
            for vw, vh, is_mob, label in (
                (1440, 900, False, "award_modal_desktop_1440"),
                (390, 844, True, "award_modal_mobile_390"),
                (360, 800, True, "award_modal_mobile_360"),
            ):
                browser.set_viewport(vw, vh, mobile=is_mob)
                browser.pump(220)
                assert_booking_modal_geometry(browser, vw=vw, vh=vh, is_mobile=is_mob, context=label)
                fig_geom = browser.eval(
                    """
                    (() => {
                      const fig = document.querySelector('#booking-handoff-modal .award-tag-figure');
                      const cells = Array.from(fig.querySelectorAll('.award-tag-cell'));
                      const fr = fig.getBoundingClientRect();
                      return {
                        scrollW: fig.scrollWidth,
                        clientW: fig.clientWidth,
                        cellRects: cells.map((c) => {
                          const r = c.getBoundingClientRect();
                          return {left: r.left, right: r.right, top: r.top, w: r.width};
                        }),
                        figLeft: fr.left,
                        figRight: fr.right,
                      };
                    })()
                    """
                )
                assert fig_geom["scrollW"] <= fig_geom["clientW"] + 1, (
                    f"[{label}] .award-tag-figure horizontal overflow: {fig_geom}"
                )
                assert len(fig_geom["cellRects"]) == 2
                assert abs(fig_geom["cellRects"][0]["top"] - fig_geom["cellRects"][1]["top"]) <= 2.0, (
                    f"[{label}] .award-tag-cells should stay side-by-side: {fig_geom['cellRects']}"
                )
                cdp_settle_and_assert_clean(browser, expected_dir="rtl", context=label)


def test_t4_post_click_rescue_strip_triggers_card_movement_zero_stub_shift_and_guide_reopen() -> None:
    with M7TestEnv() as env:
        _seed_two_destinations(env)
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ANYWHERE")

            card_count = browser.eval("document.querySelectorAll('#proposals-container .proposal-card').length")
            assert card_count >= 2, f"Expected at least 2 seeded cards (FCO + ATH), got {card_count}"

            # 1. Absent before any outbound booking click
            assert browser.eval("document.querySelectorAll('.award-help-strip').length") == 0

            # Snapshot stub rect on card 0 before strip injection
            stub_before = _stub_rect(browser, 0)

            # 2. Trigger (a): Modal CTA click on Card 0
            open_booking_modal(browser, "#proposals-container .proposal-card:nth-of-type(1)")
            browser.eval(
                """
                (() => {
                  const cta = document.querySelector('#booking-handoff-cta-group a[data-handoff-cta]');
                  cta.addEventListener('click', (e) => e.preventDefault(), { once: true });
                })()
                """
            )
            browser.real_click("#booking-handoff-cta-group a[data-handoff-cta]", after_ms=300)

            strip_after_modal = browser.eval(
                """
                (() => {
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  const strip0 = cards[0].querySelector(':scope > details.award-help-strip');
                  const stub0 = cards[0].querySelector('.proposal-pass-stub');
                  const grid0 = cards[0].querySelector('.proposal-pass-grid');
                  return {
                    totalStrips: document.querySelectorAll('.award-help-strip').length,
                    card0HasStrip: Boolean(strip0),
                    card1HasStrip: Boolean(cards[1].querySelector('.award-help-strip')),
                    stripIsOpen: Boolean(strip0 && strip0.open),
                    stripOutsideGrid: Boolean(strip0 && grid0 && !grid0.contains(strip0)),
                    stripOutsideStub: Boolean(strip0 && stub0 && !stub0.contains(strip0)),
                    hasForbiddenClass: Boolean(
                      strip0 && (
                        strip0.classList.contains('bf-details-toggle') ||
                        strip0.classList.contains('bf-details-drawer') ||
                        strip0.querySelector('.bf-details-toggle, .bf-details-drawer')
                      )
                    ),
                    summaryText: strip0 ? (strip0.querySelector('summary')?.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                  };
                })()
                """
            )
            assert strip_after_modal["totalStrips"] == 1
            assert strip_after_modal["card0HasStrip"] is True
            assert strip_after_modal["card1HasStrip"] is False
            assert strip_after_modal["stripIsOpen"] is False
            assert strip_after_modal["stripOutsideGrid"] is True
            assert strip_after_modal["stripOutsideStub"] is True
            assert strip_after_modal["hasForbiddenClass"] is False
            assert "Award available" in strip_after_modal["summaryText"]

            # 0px shift on .proposal-pass-stub (collapsed)
            stub_after_collapsed = _stub_rect(browser, 0)
            assert stub_after_collapsed == stub_before, (
                f".proposal-pass-stub shifted after strip injection: before={stub_before} after={stub_after_collapsed}"
            )

            # Open the rescue strip, check 0px shift still holds, check 3 reasons & reopen booking guide button
            browser.real_click("#proposals-container .proposal-card:nth-of-type(1) .award-help-strip-summary", after_ms=220)
            stub_after_open = _stub_rect(browser, 0)
            assert stub_after_open == stub_before, (
                f".proposal-pass-stub shifted when strip opened: before={stub_before} after={stub_after_open}"
            )

            drawer_audit = browser.eval(
                """
                (() => {
                  const strip = document.querySelector('#proposals-container .proposal-card:nth-of-type(1) details.award-help-strip');
                  return {
                    isOpen: Boolean(strip && strip.open),
                    reasonCount: strip ? strip.querySelectorAll('.award-help-reasons li').length : 0,
                    bodyText: strip ? (strip.querySelector('.award-help-strip-body')?.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    hasGuideBtn: Boolean(strip && strip.querySelector('.award-help-guide-btn[data-booking-guide-trigger="true"]')),
                  };
                })()
                """
            )
            assert drawer_audit["isOpen"] is True
            assert drawer_audit["reasonCount"] == 3
            assert "כיוון אחד לנוסע" in drawer_audit["bodyText"]
            assert drawer_audit["hasGuideBtn"] is True

            # Click reopen booking guide button -> reopens #booking-handoff-modal
            browser.real_click(".award-help-guide-btn", after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('#booking-handoff-modal.is-open') && window.__fvpTest.vis('#booking-handoff-modal'))",
                "reopened booking handoff modal",
                timeout_ms=6000,
            )
            browser.real_click("#btn-close-booking-handoff", after_ms=220)

            # 3. Trigger (b): Direct card click when guide is suppressed -> moves strip to Card 1
            browser.eval("localStorage.setItem('fvp_elal_handoff_suppress_v1', '1'); true;")
            browser.eval(
                """
                (() => {
                  const link1 = document.querySelector('#proposals-container .proposal-card:nth-of-type(2) a.btn-elal-book[data-elal-book-link="true"]');
                  link1.addEventListener('click', (e) => e.preventDefault(), { once: true });
                })()
                """
            )
            browser.real_click("#proposals-container .proposal-card:nth-of-type(2) a.btn-elal-book[data-elal-book-link='true']", after_ms=250)
            moved_direct = browser.eval(
                """
                (() => {
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  return {
                    total: document.querySelectorAll('.award-help-strip').length,
                    c0: Boolean(cards[0].querySelector('.award-help-strip')),
                    c1: Boolean(cards[1].querySelector('.award-help-strip')),
                    modalOpen: Boolean(document.querySelector('#booking-handoff-modal.is-open')),
                  };
                })()
                """
            )
            assert moved_direct == {"total": 1, "c0": False, "c1": True, "modalOpen": False}

            # 4. Trigger (c1): Middle-click auxclick (button: 1) on Card 0 link -> moves strip to Card 0 without preventDefault
            browser.eval("localStorage.removeItem('fvp_elal_handoff_suppress_v1'); true;")
            aux_card0 = browser.eval(
                """
                (() => {
                  const link0 = document.querySelector('#proposals-container .proposal-card:nth-of-type(1) a.btn-elal-book[data-elal-book-link="true"]');
                  const ev = new MouseEvent('auxclick', { bubbles: true, cancelable: true, button: 1 });
                  link0.dispatchEvent(ev);
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  return {
                    defaultPrevented: ev.defaultPrevented,
                    total: document.querySelectorAll('.award-help-strip').length,
                    c0: Boolean(cards[0].querySelector('.award-help-strip')),
                    c1: Boolean(cards[1].querySelector('.award-help-strip')),
                  };
                })()
                """
            )
            assert aux_card0 == {"defaultPrevented": False, "total": 1, "c0": True, "c1": False}

            # 5. Trigger (c2): Middle-click auxclick (button: 1) on modal CTA for Card 1 -> moves strip to Card 1
            open_booking_modal(browser, "#proposals-container .proposal-card:nth-of-type(2)")
            aux_modal = browser.eval(
                """
                (() => {
                  const cta = document.querySelector('#booking-handoff-cta-group a[data-handoff-cta]');
                  const ev = new MouseEvent('auxclick', { bubbles: true, cancelable: true, button: 1 });
                  cta.dispatchEvent(ev);
                  const cards = Array.from(document.querySelectorAll('#proposals-container .proposal-card'));
                  return {
                    defaultPrevented: ev.defaultPrevented,
                    total: document.querySelectorAll('.award-help-strip').length,
                    c0: Boolean(cards[0].querySelector('.award-help-strip')),
                    c1: Boolean(cards[1].querySelector('.award-help-strip')),
                  };
                })()
                """
            )
            assert aux_modal == {"defaultPrevented": False, "total": 1, "c0": False, "c1": True}
            browser.real_click("#btn-close-booking-handoff", after_ms=200)

            # 6. Disappears completely on a new search
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")
            assert browser.eval("document.querySelectorAll('.award-help-strip').length") == 0
            cdp_settle_and_assert_clean(browser, expected_dir="rtl", context="award_strip_lifecycle")


def test_t4_info_banner_disclosure_and_bilingual_he_en_switch_preserves_open_strip() -> None:
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        env.clear_all_bonus_rows()
        assert env.sync_roundtrip("FCO", CLEAN_DEP, CLEAN_RET, out_econ="2+", in_econ="2+", client=guest).status_code == 200
        base_url, _ = env.start_live_server()

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.navigate(f"{base_url}/")
            wait_spa_boot(browser)
            run_specific_search_in_browser(browser, dep_date=CLEAN_DEP, ret_date=CLEAN_RET, dest_value="ROM")

            # 1. Open info banner disclosure and verify 4th paragraph (.results-info-award-tag) in Hebrew
            browser.real_click("#inventory-freshness-banner summary.results-info-summary", after_ms=220)
            banner_he = browser.eval(
                """
                (() => {
                  const details = document.querySelector('#inventory-freshness-banner details.results-info-disclosure');
                  const ps = Array.from(details.querySelectorAll('.freshness-info-body > p'));
                  const classes = ps.map((p) => p.className);
                  const awardP = details.querySelector('.results-info-award-tag');
                  return {
                    isOpen: Boolean(details && details.open),
                    classes,
                    awardText: awardP ? (awardP.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    fullText: (details.textContent || '').replace(/\\s+/g, ' ').trim(),
                  };
                })()
                """
            )
            assert banner_he["isOpen"] is True
            assert banner_he["classes"] == [
                "results-info-sync-line",
                "results-info-twoplus",
                "results-info-award-tag",
                "results-info-disclaimer",
            ]
            assert "Award available" in banner_he["awardText"]
            assert "כיוון אחד לנוסע" in banner_he["awardText"]
            for tok in _FORBIDDEN_RUNTIME_TOKENS:
                assert tok not in banner_he["fullText"].casefold(), f"Forbidden token {tok!r} in HE info banner"

            # 2. Trigger post-click rescue strip and open it before switching HE -> EN
            browser.eval("localStorage.setItem('fvp_elal_handoff_suppress_v1', '1'); true;")
            browser.eval(
                """
                (() => {
                  const link = document.querySelector('#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link="true"]');
                  link.addEventListener('click', (e) => e.preventDefault(), { once: true });
                })()
                """
            )
            browser.real_click("#proposals-container .proposal-card a.btn-elal-book[data-elal-book-link='true']", after_ms=220)
            browser.real_click("#proposals-container .proposal-card .award-help-strip-summary", after_ms=220)
            assert browser.eval("Boolean(document.querySelector('details.award-help-strip')?.open)") is True

            # 3. Switch HE -> EN and verify ALL 3 touchpoints + open-state preservation + zero Hebrew + zero 3-letter caps on card front
            toggle_locale_via_ui(browser, after_ms=350)
            cdp_settle_and_assert_clean(browser, expected_dir="ltr", expected_lang="en", context="award_en_switch")

            en_state = browser.eval(
                """
                (() => {
                  const infoDetails = document.querySelector('#inventory-freshness-banner details.results-info-disclosure');
                  const infoAward = infoDetails ? (infoDetails.querySelector('.results-info-award-tag')?.textContent || '').replace(/\\s+/g, ' ').trim() : '';
                  const card = document.querySelector('#proposals-container .proposal-card');
                  const strip = card ? card.querySelector('details.award-help-strip') : null;
                  const front = card ? card.cloneNode(true) : null;
                  if (front) {
                    front.querySelectorAll('.bf-details-drawer, .kpi-tooltip, .card-more-menu, [role="tooltip"], [hidden]').forEach((n) => n.remove());
                  }
                  return {
                    infoOpen: Boolean(infoDetails && infoDetails.open),
                    infoAward,
                    stripOpen: Boolean(strip && strip.open),
                    stripText: strip ? (strip.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    cardFrontText: front ? (front.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                  };
                })()
                """
            )
            assert en_state["infoOpen"] is True
            assert "Award available" in en_state["infoAward"]
            assert "one direction per traveller" in en_state["infoAward"]
            assert _HEBREW_RE.findall(en_state["infoAward"]) == []

            assert en_state["stripOpen"] is True, "Open .award-help-strip must remain open across HE->EN switch"
            assert "Not seeing Award available on EL AL's site?" in en_state["stripText"]
            assert "Open the booking guide" in en_state["stripText"]
            assert _HEBREW_RE.findall(en_state["stripText"]) == []
            assert _THREE_UPPER_RE.findall(en_state["cardFrontText"]) == [], (
                f"3-letter ALL-CAPS token leaked onto EN card front: {_THREE_UPPER_RE.findall(en_state['cardFrontText'])}"
            )
            for tok in _FORBIDDEN_RUNTIME_TOKENS:
                assert tok not in en_state["infoAward"].casefold()
                assert tok not in en_state["stripText"].casefold()

            # 4. Reopen modal via the EN rescue strip button and verify Touchpoint 1 in English
            browser.real_click(".award-help-guide-btn", after_ms=300)
            browser.wait_until(
                "Boolean(document.querySelector('#booking-handoff-modal.is-open') && window.__fvpTest.vis('#booking-handoff-modal'))",
                "reopened EN booking modal",
                timeout_ms=6000,
            )
            modal_en = browser.eval(
                """
                (() => {
                  const step2 = document.querySelectorAll('#booking-handoff-modal .handoff-step')[1];
                  return {
                    step2Text: step2 ? (step2.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                    pillText: step2 ? (step2.querySelector('.award-tag-pill')?.textContent || '').trim() : '',
                  };
                })()
                """
            )
            assert modal_en["pillText"] == "Award available"
            assert "How to spot a bonus ticket on EL AL's site" in modal_en["step2Text"]
            assert "one direction per traveller" in modal_en["step2Text"]
            assert _HEBREW_RE.findall(modal_en["step2Text"]) == []
            for tok in _FORBIDDEN_RUNTIME_TOKENS:
                assert tok not in modal_en["step2Text"].casefold()
            assert_booking_modal_geometry(browser, vw=1440, vh=900, is_mobile=False, context="award_modal_en_desktop")

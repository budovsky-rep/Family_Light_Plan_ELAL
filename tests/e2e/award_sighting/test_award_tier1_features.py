"""Tier 1 Static & Contract Tests for Stage 1 (Feature 4: `Award available`).

Pure `pytest` functions only (ZERO `unittest.TestCase` classes) so the legacy
4-tier `unittest` runner stays at its exact 400-test count.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parents[3]
APP_JS_PATH = REPO_ROOT / "frontend/src/app.js"
APP_CSS_PATH = REPO_ROOT / "frontend/src/styles/app.css"
SW_JS_PATH = REPO_ROOT / "frontend/public/sw.js"

CLIENT_ASSET_PATHS = (
    REPO_ROOT / "frontend/index.html",
    REPO_ROOT / "frontend/src/app.js",
    REPO_ROOT / "frontend/src/m6_features.js",
    REPO_ROOT / "frontend/src/styles/app.css",
    REPO_ROOT / "frontend/src/styles/m6_features.css",
    REPO_ROOT / "frontend/public/manifest.webmanifest",
    REPO_ROOT / "frontend/src/types/domain.ts",
)

EXPECTED_APP_CSS_MIN_WIDTHS = [560, 640, 768, 900, 1024, 1180, 1260, 1280, 1360, 1440]

FORBIDDEN_SUBSTRINGS_CASEFOLD = (
    "מחיר",
    "price",
    "מזומן",
    "הערכת",
    "נקודות:",
    "נקודות מתמיד",
    "matmid points",
    "תעריפי ייחוס",
    "¢",
)


def _extract_js_function(source: str, func_name: str) -> str:
    marker = f"function {func_name}("
    start = source.find(marker)
    assert start != -1, f"Could not find `{marker}` in frontend/src/app.js"
    brace_start = source.find("{", start)
    assert brace_start != -1, f"Could not find opening brace for `{func_name}`"
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    escaped = False
    for i in range(brace_start, len(source)):
        ch = source[i]
        if escaped:
            escaped = False
            continue
        if ch == "\\" and (in_single or in_double or in_template):
            escaped = True
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == '"':
                in_double = False
            continue
        if in_template:
            if ch == "`":
                in_template = False
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "`":
            in_template = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"Unbalanced braces in `{func_name}`")


def test_t1_award_tag_present_in_all_three_touchpoints_he_and_en() -> None:
    app_js = APP_JS_PATH.read_text(encoding="utf-8")

    banner_fn = _extract_js_function(app_js, "renderInventoryFreshnessBanner")
    modal_fn = _extract_js_function(app_js, "renderBookingHandoffModalContent")
    strip_fn = _extract_js_function(app_js, "renderAwardHelpStripHtml")

    # Touchpoint 1: modal Step 2 figure + balance note
    assert "award-tag-figure" in modal_fn
    assert "award-tag-pill" in modal_fn
    assert "handoff-balance-note" in modal_fn
    assert "בונוס זמין" in modal_fn
    assert modal_fn.count("Award available") >= 3, "Expected `Award available` in pill + HE/EN balance note"
    assert "דוגמה להמחשה — כך נראה תא בונוס באתר אל על" in modal_fn
    assert "Example illustration — how a bonus cell looks on EL AL\\'s site" in modal_fn

    # Touchpoint 2: post-click rescue strip (no reopen-guide button per user decision)
    assert "award-help-strip" in strip_fn
    assert "award-help-guide-btn" not in strip_fn
    assert 'data-booking-guide-trigger="true"' not in strip_fn
    assert "בונוס זמין" in strip_fn
    assert strip_fn.count("Award available") >= 2, "Expected `Award available` in HE & EN rescue strip"
    assert "לא רואים" in strip_fn and "Not seeing" in strip_fn
    assert "bf-details-toggle" not in strip_fn
    assert "bf-details-drawer" not in strip_fn

    # Touchpoint 3: info banner 4th paragraph
    assert "results-info-award-tag" in banner_fn
    assert banner_fn.count("Award available") >= 2, "Expected `Award available` in HE & EN info disclosure"
    idx_twoplus = banner_fn.find("results-info-twoplus")
    idx_award = banner_fn.find("results-info-award-tag")
    idx_disclaimer = banner_fn.find("results-info-disclaimer")
    assert 0 < idx_twoplus < idx_award < idx_disclaimer, (
        "Expected `.results-info-award-tag` between `.results-info-twoplus` and `.results-info-disclaimer`"
    )


def test_t1_no_booking_elal_domain_in_client_assets() -> None:
    for path in CLIENT_ASSET_PATHS:
        text = path.read_text(encoding="utf-8")
        assert "booking.elal" not in text.lower(), f"Forbidden `booking.elal` reference found in {path}"


def test_t1_booking_handoff_modal_keeps_exact_three_steps_and_no_points_estimate() -> None:
    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    modal_fn = _extract_js_function(app_js, "renderBookingHandoffModalContent")

    step_items = re.findall(r'<li\s+class="handoff-step">', modal_fn)
    assert len(step_items) == 3, f"Expected exactly 3 `<li class=\"handoff-step\">` items, got {len(step_items)}"

    # v3 override: no resolveCardPointsInfo, no estimated points, no dynamic balance check
    assert "resolveCardPointsInfo" not in app_js
    assert "matmid_points_balance" not in modal_fn
    assert "min_points_one_way" not in modal_fn
    assert "min_points_per_bonus_ticket" not in modal_fn

    # No interactive controls inside .award-tag-figure or .handoff-balance-note
    fig_start = modal_fn.find("const awardTagFigureHtml")
    fig_end = modal_fn.find("const step3Title")
    assert 0 < fig_start < fig_end
    step2_addition = modal_fn[fig_start:fig_end]
    assert not re.search(r"<(?:button|a|input)\b", step2_addition, re.IGNORECASE), (
        "No <button>, <a>, or <input> allowed inside .award-tag-figure or .handoff-balance-note"
    )
    assert "handoff-warning-callout" not in step2_addition, (
        ".handoff-balance-note must NOT reuse .handoff-warning-callout"
    )


def test_t1_new_copy_and_cleaned_step2_have_zero_forbidden_words() -> None:
    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    banner_fn = _extract_js_function(app_js, "renderInventoryFreshnessBanner")
    modal_fn = _extract_js_function(app_js, "renderBookingHandoffModalContent")
    strip_fn = _extract_js_function(app_js, "renderAwardHelpStripHtml")

    # Extract specifically the new copy blocks + cleaned step2Body
    step2_slice = modal_fn[modal_fn.find("const step2Title") : modal_fn.find("const step3Title")]
    award_banner_slice = banner_fn[banner_fn.find("const awardTagExplainHtml") : banner_fn.find("const nonAffilText")]

    for label, snippet in (
        ("modal step2 + figure + balance note", step2_slice),
        ("post-click rescue strip", strip_fn),
        ("info banner award paragraph", award_banner_slice),
    ):
        low = snippet.casefold()
        for bad in FORBIDDEN_SUBSTRINGS_CASEFOLD:
            assert bad not in low, f"Forbidden substring {bad!r} found in {label}"
        assert not re.search(r"\$(?!\{|/)", snippet), f"Raw dollar sign found in {label}"
        assert "מחירי הנקודות" not in snippet
        assert "points pricing" not in low


def test_t1_fixed_one_direction_per_traveller_balance_note_and_auxclick_wiring() -> None:
    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    modal_fn = _extract_js_function(app_js, "renderBookingHandoffModalContent")
    strip_fn = _extract_js_function(app_js, "renderAwardHelpStripHtml")
    search_fn = _extract_js_function(app_js, "runVacationSearch")

    assert "לכיוון אחד לנוסע" in modal_fn
    assert "one direction per traveller" in modal_fn
    assert "כיוון אחד לנוסע" in strip_fn
    assert "one direction per traveller" in strip_fn

    assert "lastOutboundBookingProposalId: null" in app_js
    assert "state.lastOutboundBookingProposalId = null" in search_fn
    assert "addEventListener('auxclick'" in app_js
    assert app_js.count("addEventListener('auxclick'") >= 2, (
        "Expected auxclick listeners on both #booking-handoff-cta-group and document.body"
    )


def test_t1_app_css_preserves_logical_properties_and_ten_breakpoints() -> None:
    css = APP_CSS_PATH.read_text(encoding="utf-8")
    assert re.findall(r"(?i)(left|right|ellipsis)", css) == [], (
        "app.css must contain ZERO occurrences of left/right/ellipsis"
    )
    assert re.findall(r"@media[^{]*max-width", css, re.IGNORECASE) == [], (
        "app.css must contain ZERO @media max-width rules"
    )
    found_min_widths = [int(m) for m in re.findall(r"@media\s*\(\s*min-width:\s*(\d+)px\s*\)", css)]
    assert found_min_widths == EXPECTED_APP_CSS_MIN_WIDTHS, (
        f"Expected exact 10 @media min-width breakpoints {EXPECTED_APP_CSS_MIN_WIDTHS}, got {found_min_widths}"
    )
    for selector in (
        ".award-tag-figure",
        ".award-tag-cells",
        ".award-tag-cell",
        ".award-tag-pill",
        ".handoff-balance-note",
        ".award-help-strip",
        ".award-help-strip-summary",
        ".results-info-award-tag",
    ):
        assert selector in css, f"Missing CSS selector {selector} in app.css"
    assert ".award-help-guide-btn" not in css

    sw_text = SW_JS_PATH.read_text(encoding="utf-8")
    m = re.search(r"const CACHE_NAME = 'family-vacation-planner-v(\d+)';", sw_text)
    assert m and int(m.group(1)) >= 21, f"Expected CACHE_NAME >= v21 in sw.js, got: {sw_text[:200]}"


def test_t1_award_sighting_suite_has_zero_unittest_testcases() -> None:
    suite_dir = Path(__file__).resolve().parent
    for py_file in sorted(suite_dir.glob("test_*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    base_name = ast.unparse(base)
                    assert "TestCase" not in base_name, (
                        f"Pure-pytest file {py_file.name} must not define unittest.TestCase subclass {node.name}"
                    )

"""Tier 1 Feature & Static/HTTP Contract Tests for Stage 4 (Feature 3B: One-Way Search Mode).

Pure `pytest` functions only (ZERO `unittest.TestCase`, preserving exact 400 legacy AST count).
"""

from __future__ import annotations

import re
from pathlib import Path

from bs4 import BeautifulSoup

from tests.e2e.one_way_bonus.helpers import (
    M7TestEnv,
    clear_env_bonus_rows,
    sync_one_way_leg,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_t1_ow_html_three_equal_tabs_leaf_spans_direction_and_wide_date_field() -> None:
    """Static HTML check: 3 equal `.mode-tabs` with leaf full/short spans, direction selector, and v3 single wide date field."""
    html = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")

    mode_tabs = soup.find("div", class_="mode-tabs")
    assert mode_tabs is not None
    tabs = mode_tabs.find_all("button", class_="mode-tab-btn")
    assert [t.get("id") for t in tabs] == [
        "tab-mode-specific",
        "tab-mode-holiday",
        "tab-mode-oneway",
    ]
    assert [t.get("data-mode") for t in tabs] == [
        "SPECIFIC_DATES",
        "HOLIDAY_DIRECT_INTENT",
        "ONE_WAY_SEARCH",
    ]
    for tab in tabs:
        assert tab.get("role") == "tab"
        assert tab.has_attr("aria-selected")
        # Strict _LeafChecker invariant: buttons with child spans MUST NOT carry data-he / data-en
        assert not tab.has_attr("data-he"), f"Button {tab.get('id')} must not have data-he"
        assert not tab.has_attr("data-en"), f"Button {tab.get('id')} must not have data-en"
        full_sp = tab.find("span", class_="mode-tab-label-full")
        short_sp = tab.find("span", class_="mode-tab-label-short")
        assert full_sp is not None and short_sp is not None
        for sp in (full_sp, short_sp):
            assert sp.find() is None, f"Span inside {tab.get('id')} must be a strict leaf"
            assert (sp.get("data-he") or "").strip()
            assert (sp.get("data-en") or "").strip()

    # Exact labels (Stage 2 upgraded #tab-mode-holiday to Smart Search)
    assert tabs[0].find(class_="mode-tab-label-full").get("data-he") == "📅 חופשה בתאריכים"
    assert tabs[0].find(class_="mode-tab-label-short").get("data-he") == "📅 תאריכים"
    assert tabs[1].find(class_="mode-tab-label-full").get("data-he") == "✨ חיפוש חכם"
    assert tabs[1].find(class_="mode-tab-label-full").get("data-en") == "✨ Smart search"
    assert tabs[1].find(class_="mode-tab-label-short").get("data-he") == "✨ חיפוש חכם"
    assert tabs[1].find(class_="mode-tab-label-short").get("data-en") == "✨ Smart"
    assert tabs[2].find(class_="mode-tab-label-full").get("data-he") == "🛫 כיוון אחד"
    assert tabs[2].find(class_="mode-tab-label-short").get("data-he") == "🛫 כיוון אחד"

    # Direction selector
    dir_wrap = soup.find(id="controls-one-way-direction")
    assert dir_wrap is not None
    assert dir_wrap.has_attr("hidden")
    dir_btns = dir_wrap.find_all("button", class_="ow-dir-btn")
    assert [b.get("data-ow-direction") for b in dir_btns] == ["OUTBOUND_ONLY", "INBOUND_ONLY"]
    for b in dir_btns:
        assert b.find() is None
        assert (b.get("data-he") or "").strip()
        assert (b.get("data-en") or "").strip()

    # v3 single wide date field + flexibility pills inside #controls-specific-dates
    c_spec = soup.find(id="controls-specific-dates")
    assert c_spec is not None
    ow_date_wrap = c_spec.find(id="controls-one-way-date-window")
    assert ow_date_wrap is not None and ow_date_wrap.has_attr("hidden")
    ow_trigger = ow_date_wrap.find(id="btn-ow-date-window-trigger")
    assert ow_trigger is not None
    assert ow_trigger.get("aria-controls") == "date-range-popover"
    assert ow_trigger.find(id="ow-date-window-display") is not None
    ow_flex_row = ow_date_wrap.find(id="controls-one-way-flex")
    assert ow_flex_row is not None
    flex_pills = ow_flex_row.find_all("button", class_="ow-flex-pill")
    assert [p.get("data-ow-flex") for p in flex_pills] == ["0", "1", "3", "7"]
    for p in flex_pills:
        assert p.find() is None
        assert (p.get("data-he") or "").strip()
        assert (p.get("data-en") or "").strip()


def test_t1_ow_css_three_columns_logical_properties_and_exact_breakpoints() -> None:
    """Static CSS check: 3-column `.mode-tabs`, zero `left|right|ellipsis`, zero `max-width`, exact 10 `min-width` blocks."""
    css = (REPO_ROOT / "frontend" / "src" / "styles" / "app.css").read_text(encoding="utf-8")
    assert re.search(
        r"\.mode-tabs\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)",
        css,
    )
    assert re.findall(r"(?i)(left|right|ellipsis)", css) == []
    assert re.findall(r"@media[^{]*max-width", css) == []
    min_widths = [
        int(x) for x in re.findall(r"@media\s*\(\s*min-width\s*:\s*(\d+)px\s*\)", css)
    ]
    assert min_widths == [560, 640, 768, 900, 1024, 1180, 1260, 1280, 1360, 1440]
    for cls in (
        ".oneway-direction-controls",
        ".ow-dir-btn",
        "#controls-specific-dates.is-oneway-mode",
        ".date-trigger-btn-wide",
        ".oneway-flex-row",
        ".ow-flex-pill",
        ".results-oneway-header",
        ".results-truncation-note",
    ):
        assert cls in css, f"Missing CSS selector {cls} in app.css"


def test_t1_ow_http_api_outbound_inbound_single_day_cabins_and_zero_bonus_suggestion() -> None:
    """Live HTTP API check for OUTBOUND_ONLY, INBOUND_ONLY, single-day window, cabin filter, total_proposals_before_cap, and zero-bonus alert suggestion."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        clear_env_bonus_rows(env)
        sync_one_way_leg(
            env,
            "FCO",
            "2027-04-12",
            "OUTBOUND",
            flight_number="LY385",
            economy_seats=0,
            premium_seats=0,
            business_seats="2+",
            client=guest,
        )
        sync_one_way_leg(
            env,
            "FCO",
            "2027-04-14",
            "INBOUND",
            flight_number="LY386",
            economy_seats="2+",
            premium_seats=0,
            business_seats=0,
            client=guest,
        )

        # OUTBOUND_ONLY single day with BUSINESS cabin
        r_out = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "OUTBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-12",
                "specific_return_date": "2027-04-12",
                "flex_days_plus_minus": 0,
                "preferred_cabins": ["BUSINESS"],
            },
        )
        assert r_out.status_code == 200, r_out.text
        d_out = r_out.json()
        assert d_out["query"]["search_direction"] == "OUTBOUND_ONLY"
        assert d_out["count"] == 1
        assert d_out["total_proposals_before_cap"] == 1
        assert d_out["proposals"][0]["itinerary"]["bonus_direction_coverage"] == "OUTBOUND_ONLY"
        assert d_out["proposals"][0]["itinerary"]["primary_cabin"] == "BUSINESS"

        # INBOUND_ONLY multi-day window
        r_in = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "INBOUND_ONLY",
                "destination_iatas": ["FCO"],
                "specific_departure_date": "2027-04-12",
                "specific_return_date": "2027-04-16",
                "flex_days_plus_minus": 0,
            },
        )
        assert r_in.status_code == 200, r_in.text
        d_in = r_in.json()
        assert d_in["query"]["search_direction"] == "INBOUND_ONLY"
        assert d_in["count"] == 1
        assert d_in["total_proposals_before_cap"] == 1
        assert d_in["proposals"][0]["itinerary"]["bonus_direction_coverage"] == "INBOUND_ONLY"
        assert d_in["proposals"][0]["itinerary"]["return_date"] == "2027-04-14"

        # Zero-result INBOUND_ONLY -> suggestion carries INBOUND_ONLY and exact window
        r_zero = guest.post(
            "/api/v1/vacations/search",
            json={
                "date_selection_mode": "SPECIFIC_DATES",
                "search_direction": "INBOUND_ONLY",
                "destination_iatas": ["ATH"],
                "specific_departure_date": "2027-04-20",
                "specific_return_date": "2027-04-20",
                "flex_days_plus_minus": 0,
            },
        )
        assert r_zero.status_code == 200, r_zero.text
        d_zero = r_zero.json()
        assert d_zero["count"] == 0
        assert d_zero["total_proposals_before_cap"] == 0
        sug = d_zero["zero_bonus_alert_suggestion"]
        assert sug["match_direction"] == "INBOUND_ONLY"
        assert sug["window_start_date"] == "2027-04-20"
        assert sug["window_end_date"] == "2027-04-20"

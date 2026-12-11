"""Comprehensive unit, API, timezone, parser, Chrome extension & invariant tests for
the El Al Tuesday 50% Points Deal feature (`elal_tuesday_deals`).

Zero live network requests to `elal.com`; isolated temporary SQLite databases only.
"""

from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import tempfile
import threading
import urllib.request
from html.parser import HTMLParser
from typing import Any

import pytest

from backend.app.main import VacationPlannerTestClient, create_http_server
from backend.app.storage_cache.repository import SQLiteRepository
from backend.app.tuesday_deal_service import (
    DEFAULT_TUESDAY_DEAL_URL,
    TuesdayDealError,
    get_israel_clock_state,
    parse_tuesday_deal_content,
    resolve_tuesday_destination,
)
from tests.e2e.m7_upgrade.harness import ChromeCDPSession, M7TestEnv

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Reference fixture matching the 24.11.2026 screenshot transcript (test-only fixture!)
FIXTURE_24_11_2026_TEXT = """
< 50% הנחה על הנקודות
מחזיקי FLY CARD מקבלים יותר!
הזמינו כרטיס טיסה בונוס ותיהנו מ-50% הנחה על הנקודות.
תקף לרכישה היום: 24.11.2026 להזמנות חדשות בלבד.

תקופות המראה:

20.12.26-31.12.26
תיירים: ורשה, טירנה, לונדון

01.01.27-31.01.27
תיירים: סופיה, ורשה, טירנה, זלצבורג, פרנקפורט, פריז, אמסטרדם
עסקים: בוקרשט, וינה, מדריד

01.02.27-28.02.27
תיירים: בוקרשט, סופיה, ורשה, טירנה, זלצבורג, ליסבון, מדריד
עסקים: סופיה, בוקרשט, פריז

*בכפוף לתנאי המבצע ותקנון מועדון הנוסע המתמיד. ט.ל.ח.
"""

FIXTURE_24_11_2026_HTML = """<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <title>50% הנחה על הנקודות</title>
  <script>window.__ignored = "עסקים: ניו יורק";</script>
  <style>.promo { color: #0b1f3a; }</style>
</head>
<body>
  <main class="weekly-points-page">
    <nav>50% הנחה על הנקודות &lt;</nav>
    <h1>מחזיקי FLY CARD מקבלים יותר!</h1>
    <p>הזמינו כרטיס טיסה בונוס ותיהנו מ-50% הנחה על הנקודות.<br>תקף לרכישה היום: 24.11.2026 להזמנות חדשות בלבד.</p>
    <h2>תקופות המראה:</h2>
    <div class="period-block">
      <p><strong><u>20.12.26-31.12.26</u></strong></p>
      <p><strong>תיירים:</strong> ורשה, טירנה, לונדון</p>
    </div>
    <div class="period-block">
      <p><strong><u>01.01.27-31.01.27</u></strong></p>
      <p><strong>תיירים:</strong> סופיה, ורשה, טירנה, זלצבורג, פרנקפורט, פריז, אמסטרדם</p>
      <p><strong>עסקים:</strong> בוקרשט, וינה, מדריד</p>
    </div>
    <div class="period-block">
      <p><strong><u>01.02.27-28.02.27</u></strong></p>
      <p><strong>תיירים:</strong> בוקרשט, סופיה, ורשה, טירנה, זלצבורג, ליסבון, מדריד</p>
      <p><strong>עסקים:</strong> סופיה, בוקרשט, פריז</p>
    </div>
    <footer>*בכפוף לתנאי המבצע. ט.ל.ח.</footer>
  </main>
</body>
</html>
"""

WAF_247_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8">
<script type="text/javascript" src="/kramericaindustries.ac_v2.lib.js"></script>
<script type="text/javascript">;;window.rbzns={"location_host":"www.elal.com","bereshit":"1"};winsocks();</script>
</head><body></body></html>"""

WAF_492_HTML = """<html><head></head><body>access denied.<br>
=======================<br>
Client IP:35.228.0.56<br>
Host_Domain:www.elal.com<br>
Status_Code:492<br>
Request_ID:3d6a0c8cde638ce5c969d0462c780cbf<br>
</body></html>"""


# ===========================================================================
# 1. Parser & Destination Mapping Tests
# ===========================================================================
@pytest.mark.parametrize(
    "kwargs",
    [
        {"raw_text": FIXTURE_24_11_2026_TEXT},
        {"raw_text": " ".join(FIXTURE_24_11_2026_TEXT.split())},
        {"raw_html": FIXTURE_24_11_2026_HTML},
    ],
)
def test_parse_24_11_2026_reference_economy_only_and_zero_business_bleed(
    kwargs: dict[str, Any],
) -> None:
    parsed = parse_tuesday_deal_content(**kwargs, ingestion_method="browser_extension")
    assert parsed["deal_date"] == "2026-11-24"
    assert parsed["discount_pct"] == 50
    assert "FLY CARD" in parsed["headline_he"]
    assert len(parsed["periods"]) == 3

    p1, p2, p3 = parsed["periods"]
    assert (p1["start_date"], p1["end_date"], p1["label"]) == (
        "2026-12-20",
        "2026-12-31",
        "20.12.26-31.12.26",
    )
    assert [d["search_code"] for d in p1["economy_destinations"]] == ["WAW", "TIA", "LON"]

    assert (p2["start_date"], p2["end_date"], p2["label"]) == (
        "2027-01-01",
        "2027-01-31",
        "01.01.27-31.01.27",
    )
    p2_codes = [d["search_code"] for d in p2["economy_destinations"]]
    assert p2_codes == ["SOF", "WAW", "TIA", "SZG", "FRA", "PAR", "AMS"]
    # Business cities in period 2 (בוקרשט=OTP, וינה=VIE, מדריד=MAD) MUST NOT leak
    for biz_only in ("OTP", "VIE", "MAD"):
        assert biz_only not in p2_codes

    assert (p3["start_date"], p3["end_date"], p3["label"]) == (
        "2027-02-01",
        "2027-02-28",
        "01.02.27-28.02.27",
    )
    p3_codes = [d["search_code"] for d in p3["economy_destinations"]]
    assert p3_codes == ["OTP", "SOF", "WAW", "TIA", "SZG", "LIS", "MAD"]
    # Business city in period 3 (פריז=PAR) MUST NOT leak
    assert "PAR" not in p3_codes

    # All 11 unique Economy cities are matched with accurate metro expansion
    all_econ_dests = {
        d["search_code"]: d
        for p in parsed["periods"]
        for d in p["economy_destinations"]
    }
    assert len(all_econ_dests) == 11
    assert all(d["matched"] is True for d in all_econ_dests.values())
    assert all_econ_dests["LON"]["airport_iatas"] == ["LHR", "LTN"]
    assert all_econ_dests["PAR"]["airport_iatas"] == ["CDG"]
    assert all_econ_dests["TIA"]["city_he"] == "טירנה"
    assert all_econ_dests["SZG"]["city_he"] == "זלצבורג"

    # Strict multi-cabin isolation: Premium empty across all periods; Business accurately parsed
    assert p1["premium_destinations"] == []
    assert p2["premium_destinations"] == []
    assert p3["premium_destinations"] == []

    assert p1["business_destinations"] == []
    p2_biz_codes = [d["search_code"] for d in p2["business_destinations"]]
    assert p2_biz_codes == ["OTP", "VIE", "MAD"]
    p3_biz_codes = [d["search_code"] for d in p3["business_destinations"]]
    assert p3_biz_codes == ["SOF", "OTP", "PAR"]
    # Economy-only cities from period 3 MUST NOT leak into business_destinations
    for econ_only in ("WAW", "TIA", "SZG", "LIS", "MAD"):
        assert econ_only not in p3_biz_codes

    all_biz_dests = {
        d["search_code"]: d
        for p in parsed["periods"]
        for d in p["business_destinations"]
    }
    assert len(all_biz_dests) == 5
    assert set(all_biz_dests.keys()) == {"OTP", "VIE", "MAD", "SOF", "PAR"}
    assert all(d["matched"] is True for d in all_biz_dests.values())
    assert all_biz_dests["VIE"]["city_he"] == "וינה"
    assert all_biz_dests["VIE"]["city_en"] == "Vienna"

    all_union_codes = set(all_econ_dests.keys()) | set(all_biz_dests.keys())
    assert len(all_union_codes) == 12
    assert parsed["available_cabins"] == ["ECONOMY", "BUSINESS"]


def test_parser_inline_business_premium_english_and_unmatched_city() -> None:
    inline_text = """
    תקף לרכישה היום: 01.12.2026
    10.03.27-20.03.27
    תיירים: אתונה, רומא, רייקיאוויק עסקים: לונדון, וינה פרימיום: טוקיו
    05.04.27-15.04.27
    Economy: Warsaw, Paris Business: Vienna, Madrid
    """
    parsed = parse_tuesday_deal_content(raw_text=inline_text, ingestion_method="browser_paste")
    assert parsed["deal_date"] == "2026-12-01"
    assert len(parsed["periods"]) == 2
    assert parsed["available_cabins"] == ["ECONOMY", "PREMIUM", "BUSINESS"]

    p1 = parsed["periods"][0]
    p1_dests = p1["economy_destinations"]
    assert [d["search_code"] for d in p1_dests] == ["ATH", "ROM", None]
    assert p1_dests[2]["city_he"] == "רייקיאוויק"
    assert p1_dests[2]["matched"] is False
    assert p1_dests[2]["airport_iatas"] == []
    assert [d["search_code"] for d in p1["business_destinations"]] == ["LON", "VIE"]
    assert [d["search_code"] for d in p1["premium_destinations"]] == ["TYO"]

    p2 = parsed["periods"][1]
    p2_dests = p2["economy_destinations"]
    assert [d["search_code"] for d in p2_dests] == ["WAW", "PAR"]
    assert "VIE" not in [d["search_code"] for d in p2_dests]
    assert "MAD" not in [d["search_code"] for d in p2_dests]
    assert p2["premium_destinations"] == []
    assert [d["search_code"] for d in p2["business_destinations"]] == ["VIE", "MAD"]


FIXTURE_ALL_THREE_CABINS_TEXT = """
תקף לרכישה היום: 08.12.2026

10.01.27-25.01.27
מחלקת תיירים: ורשה, אתונה, פריז
תיירים פרימיום: פריז, טוקיו, ניו יורק
מחלקת עסקים: וינה, ניו יורק

01.02.27-20.02.27
Economy Class: London, Rome
Premium Economy Class: Bangkok, Tokyo
Business Class: Madrid, Vienna

*בכפוף לתנאי המבצע. ט.ל.ח.
"""

FIXTURE_ALL_THREE_CABINS_HTML = """<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <script>window.__noise = "עסקים: אמסטרדם; פרימיום: מדריד";</script>
</head>
<body>
  <main>
    <p>תקף לרכישה היום: 08.12.2026</p>
    <section>
      <h3>10.01.27-25.01.27</h3>
      <p><strong>מחלקת תיירים:</strong> ורשה, אתונה, פריז</p>
      <p><strong>תיירים פרימיום:</strong> פריז, טוקיו, ניו יורק</p>
      <p><strong>מחלקת עסקים:</strong> וינה, ניו יורק</p>
    </section>
    <section>
      <h3>01.02.27-20.02.27</h3>
      <p><strong>Economy Class:</strong> London, Rome</p>
      <p><strong>Premium Economy Class:</strong> Bangkok, Tokyo</p>
      <p><strong>Business Class:</strong> Madrid, Vienna</p>
    </section>
    <footer>*בכפוף לתנאי המבצע. ט.ל.ח.</footer>
  </main>
</body>
</html>
"""


@pytest.mark.parametrize(
    "kwargs",
    [
        {"raw_text": FIXTURE_ALL_THREE_CABINS_TEXT},
        {"raw_text": " ".join(FIXTURE_ALL_THREE_CABINS_TEXT.split())},
        {"raw_html": FIXTURE_ALL_THREE_CABINS_HTML},
    ],
)
def test_parser_all_three_cabins_multiline_singleline_html_and_premium_variants(
    kwargs: dict[str, Any],
) -> None:
    parsed = parse_tuesday_deal_content(**kwargs, ingestion_method="browser_extension")
    assert parsed["deal_date"] == "2026-12-08"
    assert parsed["available_cabins"] == ["ECONOMY", "PREMIUM", "BUSINESS"]
    assert len(parsed["periods"]) == 2

    p1, p2 = parsed["periods"]
    # Period 1: "תיירים פרימיום:" must be classified strictly as PREMIUM, never ECONOMY
    assert [d["search_code"] for d in p1["economy_destinations"]] == ["WAW", "ATH", "PAR"]
    assert [d["search_code"] for d in p1["premium_destinations"]] == ["PAR", "TYO", "NYC"]
    assert [d["search_code"] for d in p1["business_destinations"]] == ["VIE", "NYC"]
    # Period 2: "Premium Economy Class:" must be classified strictly as PREMIUM, never ECONOMY
    assert [d["search_code"] for d in p2["economy_destinations"]] == ["LON", "ROM"]
    assert [d["search_code"] for d in p2["premium_destinations"]] == ["BKK", "TYO"]
    assert [d["search_code"] for d in p2["business_destinations"]] == ["MAD", "VIE"]

    # Also verify bare "Premium Economy:" variant
    bare_pe = parse_tuesday_deal_content(
        raw_text="תקף לרכישה היום: 08.12.2026\n10.01.27-20.01.27\nPremium Economy: Tokyo, Paris\nEconomy: Warsaw",
        ingestion_method="browser_paste",
    )
    assert bare_pe["available_cabins"] == ["ECONOMY", "PREMIUM"]
    assert [d["search_code"] for d in bare_pe["periods"][0]["premium_destinations"]] == ["TYO", "PAR"]
    assert [d["search_code"] for d in bare_pe["periods"][0]["economy_destinations"]] == ["WAW"]
    assert bare_pe["periods"][0]["business_destinations"] == []


def test_parser_non_economy_only_deals_and_waf_guard() -> None:
    # 1. Business-only page with footer Reference # / Access Denied note must parse & NOT trigger WAF_BLOCKED
    biz_only_text = (
        "תקף לרכישה היום: 15.12.2026\n"
        "05.01.27-20.01.27\n"
        "עסקים: וינה, מדריד, פריז\n"
        "*בכפוף לתנאי המבצע. Reference #4422 (Access Denied troubleshooting note)."
    )
    r_biz = parse_tuesday_deal_content(raw_text=biz_only_text, ingestion_method="browser_extension")
    assert r_biz["deal_date"] == "2026-12-15"
    assert r_biz["available_cabins"] == ["BUSINESS"]
    assert len(r_biz["periods"]) == 1
    assert r_biz["periods"][0]["economy_destinations"] == []
    assert r_biz["periods"][0]["premium_destinations"] == []
    assert [d["search_code"] for d in r_biz["periods"][0]["business_destinations"]] == [
        "VIE",
        "MAD",
        "PAR",
    ]

    # 2. Premium-only page (no Economy, no Business) with footer Reference # note
    prem_only_text = (
        "תקף לרכישה היום: 15.12.2026\n"
        "10.02.27-25.02.27\n"
        "תיירים פרימיום: טוקיו, ניו יורק\n"
        "*בכפוף לתנאי המבצע. Reference #5533"
    )
    r_prem = parse_tuesday_deal_content(raw_text=prem_only_text, ingestion_method="browser_paste")
    assert r_prem["available_cabins"] == ["PREMIUM"]
    assert len(r_prem["periods"]) == 1
    assert r_prem["periods"][0]["economy_destinations"] == []
    assert r_prem["periods"][0]["business_destinations"] == []
    assert [d["search_code"] for d in r_prem["periods"][0]["premium_destinations"]] == ["TYO", "NYC"]


def test_parser_html_business_and_premium_only_with_waf_footer_regression() -> None:
    """Bug 1 regression: valid HTML Business-only (tag before colon) and Premium-only (&nbsp; entities) with Reference # footer MUST NOT trigger WAF_BLOCKED."""
    biz_html = (
        "<html><body><main>"
        "<p>תקף לרכישה היום: 15.12.2026</p>"
        "<p>05.01.27-20.01.27</p>"
        "<p><strong>עסקים</strong>: וינה, מדריד</p>"
        "<footer>Reference #18.9999</footer>"
        "</main></body></html>"
    )
    r_biz = parse_tuesday_deal_content(raw_html=biz_html, ingestion_method="browser_extension")
    assert r_biz["deal_date"] == "2026-12-15"
    assert r_biz["available_cabins"] == ["BUSINESS"]
    assert len(r_biz["periods"]) == 1
    assert r_biz["periods"][0]["economy_destinations"] == []
    assert r_biz["periods"][0]["premium_destinations"] == []
    assert [d["search_code"] for d in r_biz["periods"][0]["business_destinations"] if d["matched"]] == [
        "VIE",
        "MAD",
    ]

    prem_html = (
        "<html><body><main>"
        "<p>תקף לרכישה היום: 15.12.2026</p>"
        "<p>10.02.27-25.02.27</p>"
        "<p>מחלקת&nbsp;פרימיום&nbsp;: לונדון, ניו יורק</p>"
        "<footer>Reference #18.9999</footer>"
        "</main></body></html>"
    )
    r_prem = parse_tuesday_deal_content(raw_html=prem_html, ingestion_method="browser_extension")
    assert r_prem["deal_date"] == "2026-12-15"
    assert r_prem["available_cabins"] == ["PREMIUM"]
    assert len(r_prem["periods"]) == 1
    assert r_prem["periods"][0]["economy_destinations"] == []
    assert r_prem["periods"][0]["business_destinations"] == []
    assert [d["search_code"] for d in r_prem["periods"][0]["premium_destinations"] if d["matched"]] == [
        "LON",
        "NYC",
    ]


def test_parser_hard_stop_on_first_class_and_url_resets_active_cabin() -> None:
    # 1. Hard stop on "ראשונה:" prevents leakage into previous cabin & ignores continuation lines
    first_stop_multiline = (
        "תקף לרכישה היום: 22.12.2026\n"
        "10.01.27-20.01.27\n"
        "תיירים: ורשה\n"
        "עסקים: וינה\n"
        "ראשונה: לונדון, פריז\n"
        "רומא, אתונה\n"
    )
    r1 = parse_tuesday_deal_content(raw_text=first_stop_multiline, ingestion_method="browser_paste")
    assert r1["available_cabins"] == ["ECONOMY", "BUSINESS"]
    p1 = r1["periods"][0]
    assert [d["search_code"] for d in p1["economy_destinations"]] == ["WAW"]
    assert p1["premium_destinations"] == []
    assert [d["search_code"] for d in p1["business_destinations"]] == ["VIE"]

    # 2. Inline English "First Class:" drops First cities while preserving later supported cabin markers
    first_stop_inline = (
        "תקף לרכישה היום: 22.12.2026\n"
        "10.01.27-20.01.27\n"
        "Economy: Warsaw First Class: London, Paris Business: Vienna First: Rome"
    )
    r2 = parse_tuesday_deal_content(raw_text=first_stop_inline, ingestion_method="browser_paste")
    p2 = r2["periods"][0]
    assert [d["search_code"] for d in p2["economy_destinations"]] == ["WAW"]
    assert [d["search_code"] for d in p2["business_destinations"]] == ["VIE"]
    assert p2["premium_destinations"] == []

    # 3. Page with ONLY First class raises NO_DEAL_FOUND (422)
    for only_first in (
        "תקף לרכישה היום: 22.12.2026\n10.01.27-20.01.27\nראשונה: לונדון, פריז",
        "תקף לרכישה היום: 22.12.2026\n10.01.27-20.01.27\nFirst: London, Paris",
    ):
        with pytest.raises(TuesdayDealError) as exc_info:
            parse_tuesday_deal_content(raw_text=only_first, ingestion_method="browser_paste")
        assert exc_info.value.error_code == "NO_DEAL_FOUND"
        assert exc_info.value.status_code == 422

    # 4. URL on or following a cabin marker resets active_cabin so subsequent lines do NOT bleed
    url_on_marker = (
        "תקף לרכישה היום: 22.12.2026\n"
        "10.01.27-20.01.27\n"
        "תיירים: ורשה\n"
        "עסקים: https://www.elal.com/promo\n"
        "מדריד, רומא\n"
    )
    r_url1 = parse_tuesday_deal_content(raw_text=url_on_marker, ingestion_method="browser_paste")
    assert [d["search_code"] for d in r_url1["periods"][0]["economy_destinations"]] == ["WAW"]
    assert r_url1["periods"][0]["business_destinations"] == []

    url_continuation = (
        "תקף לרכישה היום: 22.12.2026\n"
        "10.01.27-20.01.27\n"
        "עסקים: וינה\n"
        "https://www.elal.com/promo\n"
        "מדריד\n"
    )
    r_url2 = parse_tuesday_deal_content(raw_text=url_continuation, ingestion_method="browser_paste")
    assert [d["search_code"] for d in r_url2["periods"][0]["business_destinations"]] == ["VIE"]


def test_parser_structured_periods_multi_cabin_and_duplicate_merge() -> None:
    # Duplicate date range across two structured blocks merges each cabin independently
    parsed = parse_tuesday_deal_content(
        deal_date="2026-12-01",
        periods=[
            {
                "start_date": "2027-01-01",
                "end_date": "2027-01-31",
                "economy_destinations": ["ורשה", "פריז"],
                "business_destinations": ["וינה"],
            },
            {
                "start_date": "2027-01-01",
                "end_date": "2027-01-31",
                "economy_destinations": ["פריז", "לונדון"],
                "premium_destinations": ["טוקיו"],
                "business_destinations": ["וינה", "מדריד"],
            },
            {
                "start_date": "2027-02-01",
                "end_date": "2027-02-15",
                "business_destinations": ["סופיה"],
            },
        ],
    )
    assert parsed["available_cabins"] == ["ECONOMY", "PREMIUM", "BUSINESS"]
    assert len(parsed["periods"]) == 2
    p1, p2 = parsed["periods"]
    assert [d["search_code"] for d in p1["economy_destinations"]] == ["WAW", "PAR", "LON"]
    assert [d["search_code"] for d in p1["premium_destinations"]] == ["TYO"]
    assert [d["search_code"] for d in p1["business_destinations"]] == ["VIE", "MAD"]
    assert p2["economy_destinations"] == []
    assert p2["premium_destinations"] == []
    assert [d["search_code"] for d in p2["business_destinations"]] == ["SOF"]

    # Non-list cabin field or missing all 3 cabin fields rejected with INVALID_PAYLOAD
    with pytest.raises(TuesdayDealError) as exc_bad_type:
        parse_tuesday_deal_content(
            deal_date="2026-12-01",
            periods=[
                {
                    "start_date": "2027-01-01",
                    "end_date": "2027-01-10",
                    "business_destinations": "וינה",
                }
            ],
        )
    assert exc_bad_type.value.error_code == "INVALID_PAYLOAD"

    with pytest.raises(TuesdayDealError) as exc_missing_all:
        parse_tuesday_deal_content(
            deal_date="2026-12-01",
            periods=[{"start_date": "2027-01-01", "end_date": "2027-01-10"}],
        )
    assert exc_missing_all.value.error_code == "INVALID_PAYLOAD"


@pytest.mark.parametrize("waf_payload", [WAF_247_HTML, WAF_492_HTML])
def test_parser_rejects_waf_block_pages(waf_payload: str) -> None:
    with pytest.raises(TuesdayDealError) as exc_info:
        parse_tuesday_deal_content(raw_html=waf_payload)
    assert exc_info.value.error_code == "WAF_BLOCKED"
    assert exc_info.value.status_code == 422


def test_parser_rejects_empty_and_invalid_payloads() -> None:
    with pytest.raises(TuesdayDealError) as exc1:
        parse_tuesday_deal_content(raw_text="שלום עולם ללא תאריכים או יעדים")
    assert exc1.value.error_code == "NO_DEAL_FOUND"

    with pytest.raises(TuesdayDealError) as exc2:
        parse_tuesday_deal_content(raw_text=FIXTURE_24_11_2026_TEXT, deal_date="not-a-date")
    assert exc2.value.error_code == "INVALID_PAYLOAD"

    with pytest.raises(TuesdayDealError) as exc3:
        parse_tuesday_deal_content(
            deal_date="2026-11-24",
            periods=[
                {
                    "start_date": "2027-01-20",
                    "end_date": "2027-01-10",
                    "economy_destinations": ["ורשה"],
                }
            ],
        )
    assert exc3.value.error_code == "INVALID_PAYLOAD"


def test_destination_resolver_handles_geresh_and_parentheticals() -> None:
    gva = resolve_tuesday_destination("ז'נבה")
    assert gva["matched"] is True and gva["search_code"] == "GVA"
    gva2 = resolve_tuesday_destination("ז׳נבה")
    assert gva2["matched"] is True and gva2["search_code"] == "GVA"
    tia = resolve_tuesday_destination("טירנה (הריביירה האלבנית)")
    assert tia["matched"] is True and tia["search_code"] == "TIA"
    lon = resolve_tuesday_destination("לונדון")
    assert lon["matched"] is True and lon["search_code"] == "LON"
    assert lon["airport_iatas"] == ["LHR", "LTN"]


def test_parser_prevents_cross_period_bleed_on_invalid_or_reversed_date_ranges() -> None:
    # 1. Invalid calendar date (29.02.27 in non-leap year) following valid period
    invalid_after_valid = (
        "20.12.26-31.12.26\n"
        "תיירים: ורשה, לונדון\n"
        "עסקים: וינה\n"
        "01.02.27-29.02.27\n"
        "תיירים: מדריד, ליסבון"
    )
    r1 = parse_tuesday_deal_content(raw_text=invalid_after_valid, deal_date="2026-11-24")
    assert len(r1["periods"]) == 1
    assert [d["search_code"] for d in r1["periods"][0]["economy_destinations"]] == ["WAW", "LON"]

    # 2. Reversed date range (31.12.26-20.12.26) following valid period
    reversed_after_valid = (
        "20.12.26-31.12.26\n"
        "תיירים: ורשה, לונדון\n"
        "31.12.26-20.12.26\n"
        "תיירים: מדריד, ליסבון"
    )
    r2 = parse_tuesday_deal_content(raw_text=reversed_after_valid, deal_date="2026-11-24")
    assert len(r2["periods"]) == 1
    assert [d["search_code"] for d in r2["periods"][0]["economy_destinations"]] == ["WAW", "LON"]

    # 3. Valid -> Invalid -> Valid preserves both valid periods with zero bleed
    sandwiched = (
        "20.12.26-31.12.26\n"
        "תיירים: ורשה, לונדון\n"
        "01.02.27-29.02.27\n"
        "תיירים: מדריד, ליסבון\n"
        "01.03.27-15.03.27\n"
        "תיירים: פריז, אמסטרדם"
    )
    r3 = parse_tuesday_deal_content(raw_text=sandwiched, deal_date="2026-11-24")
    assert len(r3["periods"]) == 2
    assert [d["search_code"] for d in r3["periods"][0]["economy_destinations"]] == ["WAW", "LON"]
    assert [d["search_code"] for d in r3["periods"][1]["economy_destinations"]] == ["PAR", "AMS"]


def test_parser_enforces_strict_https_only_source_url() -> None:
    sample = "20.12.26-31.12.26\nתיירים: ורשה"
    # Plaintext http://www.elal.com/... MUST normalize to HTTPS DEFAULT_TUESDAY_DEAL_URL
    r_http = parse_tuesday_deal_content(
        raw_text=sample,
        deal_date="2026-11-24",
        source_url="http://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points",
    )
    assert r_http["source_url"] == DEFAULT_TUESDAY_DEAL_URL
    assert r_http["source_url"].startswith("https://")

    # Valid https://www.elal.com/... is preserved
    custom_https = "https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points?src=ext"
    r_https = parse_tuesday_deal_content(
        raw_text=sample,
        deal_date="2026-11-24",
        source_url=custom_https,
    )
    assert r_https["source_url"] == custom_https

    # Malicious / spoofed URLs normalize to DEFAULT_TUESDAY_DEAL_URL
    for bad_url in (
        "javascript:alert(1)",
        "https://evil-elal.com/heb/weeklypoints",
        "https://www.elal.com.evil.example/heb/weeklypoints",
    ):
        r_bad = parse_tuesday_deal_content(raw_text=sample, deal_date="2026-11-24", source_url=bad_url)
        assert r_bad["source_url"] == DEFAULT_TUESDAY_DEAL_URL


def test_parser_detects_akamai_access_denied_without_dot_and_preserves_legit_guard() -> None:
    akamai_no_dot = (
        '<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1>'
        'You don\'t have permission to access "http://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points" '
        'on this server.<p>Reference #18.8f6a1202.1700000000.abcdef</body></html>'
    )
    akamai_ref_only = (
        "<html><body>An error occurred while processing your request.<p>Reference #30.abc123</body></html>"
    )
    for waf_html in (akamai_no_dot, akamai_ref_only):
        with pytest.raises(TuesdayDealError) as exc_info:
            parse_tuesday_deal_content(raw_html=waf_html)
        assert exc_info.value.error_code == "WAF_BLOCKED"
        assert exc_info.value.status_code == 422

    # Legitimate deal page containing "Access Denied" or "Reference #" in footer text is NOT falsely blocked
    legit_with_footer = (
        "תקף לרכישה היום: 24.11.2026\n"
        "20.12.26-31.12.26\n"
        "תיירים: ורשה, לונדון\n"
        "*בכפוף לתנאי המבצע. Reference #9911 (Access Denied troubleshooting note)."
    )
    parsed = parse_tuesday_deal_content(raw_text=legit_with_footer)
    assert parsed["deal_date"] == "2026-11-24"
    assert [d["search_code"] for d in parsed["periods"][0]["economy_destinations"]] == ["WAW", "LON"]


def test_parser_fallback_slash_splitting_preserves_catalog_dual_labels() -> None:
    # Distinct cities separated by `/` resolve individually via fallback splitting
    r_slash = parse_tuesday_deal_content(
        raw_text="20.12.26-31.12.26\nתיירים: ורשה / לונדון / פריז",
        deal_date="2026-11-24",
    )
    assert [d["search_code"] for d in r_slash["periods"][0]["economy_destinations"]] == [
        "WAW",
        "LON",
        "PAR",
    ]

    # Catalog dual-label entries and parentheticals containing `/` remain intact
    r_dual = parse_tuesday_deal_content(
        raw_text="20.12.26-31.12.26\nתיירים: לפקדה / פרבזה, זלצבורג (טירול / אוסטריה)",
        deal_date="2026-11-24",
    )
    assert [d["search_code"] for d in r_dual["periods"][0]["economy_destinations"]] == [
        "PVK",
        "SZG",
    ]

    # Unmatched slash token where no sub-token matches remains a single unmatched chip
    r_unmatched = parse_tuesday_deal_content(
        raw_text="20.12.26-31.12.26\nתיירים: אלמונית / עיר עתידית",
        deal_date="2026-11-24",
    )
    dests = r_unmatched["periods"][0]["economy_destinations"]
    assert len(dests) == 1
    assert dests[0]["matched"] is False
    assert dests[0]["city_he"] == "אלמונית / עיר עתידית"


def test_parser_iso_deal_date_requires_keyword_prefix() -> None:
    # Unrelated ISO date in body copy MUST NOT be adopted as deal_date
    unrelated_iso = (
        "קוד קמפיין 2025-01-15 מבצע שבועי\n"
        "20.12.26-31.12.26\n"
        "תיירים: ורשה, לונדון"
    )
    r_unrelated = parse_tuesday_deal_content(raw_text=unrelated_iso)
    assert r_unrelated["deal_date"] == get_israel_clock_state()["israel_date"]
    assert r_unrelated["deal_date"] != "2025-01-15"

    # Explicit keyword prefix before YYYY-MM-DD IS extracted
    for tagged in (
        "deal_date: 2026-11-24\n20.12.26-31.12.26\nתיירים: ורשה",
        "תקף ליום: 2026-11-24\n20.12.26-31.12.26\nתיירים: ורשה",
        "Valid date: 2026-11-24\n20.12.26-31.12.26\nתיירים: ורשה",
    ):
        r_tagged = parse_tuesday_deal_content(raw_text=tagged)
        assert r_tagged["deal_date"] == "2026-11-24"


# ===========================================================================
# 2. Israel Timezone (`Asia/Jerusalem`) IST & IDT Midnight Boundary Tests
# ===========================================================================
@pytest.mark.parametrize(
    "as_of,expected_date,expected_is_tuesday,expected_next_tue",
    [
        # Winter IST (UTC+2): Mon 2026-11-23 -> Tue 2026-11-24 -> Wed 2026-11-25
        ("2026-11-23T21:59:00Z", "2026-11-23", False, "2026-11-24"),
        ("2026-11-23T22:00:00Z", "2026-11-24", True, "2026-12-01"),
        ("2026-11-23T22:30:00Z", "2026-11-24", True, "2026-12-01"),
        ("2026-11-24T21:59:00Z", "2026-11-24", True, "2026-12-01"),
        ("2026-11-24T22:00:00Z", "2026-11-25", False, "2026-12-01"),
        ("2026-11-24T22:30:00Z", "2026-11-25", False, "2026-12-01"),
        # Summer IDT (UTC+3): Mon 2026-07-06 -> Tue 2026-07-07 -> Wed 2026-07-08
        ("2026-07-06T20:59:00Z", "2026-07-06", False, "2026-07-07"),
        ("2026-07-06T21:00:00Z", "2026-07-07", True, "2026-07-14"),
        ("2026-07-07T20:59:00Z", "2026-07-07", True, "2026-07-14"),
        ("2026-07-07T21:00:00Z", "2026-07-08", False, "2026-07-14"),
        # Date-only strings
        ("2026-11-24", "2026-11-24", True, "2026-12-01"),
        ("2026-11-30", "2026-11-30", False, "2026-12-01"),
    ],
)
def test_israel_clock_state_ist_and_idt_midnight_boundaries(
    as_of: str,
    expected_date: str,
    expected_is_tuesday: bool,
    expected_next_tue: str,
) -> None:
    clock = get_israel_clock_state(as_of=as_of)
    assert clock["timezone"] == "Asia/Jerusalem"
    assert clock["israel_date"] == expected_date
    assert clock["is_tuesday"] is expected_is_tuesday
    assert clock["next_tuesday_date"] == expected_next_tue


def test_israel_clock_state_rejects_malformed_as_of() -> None:
    with pytest.raises(ValueError):
        get_israel_clock_state(as_of="2026-99-99")
    with pytest.raises(ValueError):
        get_israel_clock_state(as_of="invalid-timestamp")


# ===========================================================================
# 3. SQLite Table #17 & REST API (`GET` + `POST /sync` + CORS) Tests
# ===========================================================================
def test_tuesday_deal_repository_and_rest_api_end_to_end() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "tuesday_api.db"
        client = VacationPlannerTestClient(db_path=db_path)

        # Health confirms 17 tables including elal_tuesday_deals
        health = client.get("/api/v1/health").json()
        assert health["tables_count"] == 20
        assert "elal_tuesday_deals" in client.router.repository.list_tables()

        # Unloaded Tuesday returns is_tuesday=True, has_deal_for_today=False, deal=None, zeroed cabin counts
        r_empty = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24")
        assert r_empty.status_code == 200
        assert "no-store" in r_empty.headers.get("Cache-Control", "").lower()
        d_empty = r_empty.json()
        assert d_empty["is_tuesday"] is True
        assert d_empty["has_deal_for_today"] is False
        assert d_empty["deal"] is None
        assert d_empty["economy_destinations_count"] == 0
        assert d_empty["premium_destinations_count"] == 0
        assert d_empty["business_destinations_count"] == 0
        assert d_empty["total_destinations_count"] == 0
        assert d_empty["available_cabins"] == []

        # Sync 24.11.2026 deal
        r_sync = client.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={
                "raw_text": FIXTURE_24_11_2026_TEXT,
                "ingestion_method": "browser_extension",
            },
        )
        assert r_sync.status_code == 200
        d_sync = r_sync.json()
        assert d_sync["status"] == "ok"
        assert d_sync["periods_count"] == 3
        assert d_sync["economy_destinations_count"] == 11
        assert d_sync["premium_destinations_count"] == 0
        assert d_sync["business_destinations_count"] == 5
        assert d_sync["total_destinations_count"] == 12
        assert d_sync["available_cabins"] == ["ECONOMY", "BUSINESS"]
        assert d_sync["deal"]["available_cabins"] == ["ECONOMY", "BUSINESS"]

        # Monday 22:30Z = Tuesday 00:30 IST -> returns today's loaded deal + multi-cabin counts
        r_tue = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-23T22:30:00Z")
        assert r_tue.status_code == 200
        d_tue = r_tue.json()
        assert d_tue["is_tuesday"] is True
        assert d_tue["has_deal_for_today"] is True
        assert d_tue["deal"]["deal_date"] == "2026-11-24"
        assert d_tue["deal"]["available_cabins"] == ["ECONOMY", "BUSINESS"]
        assert len(d_tue["deal"]["periods"]) == 3
        assert d_tue["economy_destinations_count"] == 11
        assert d_tue["premium_destinations_count"] == 0
        assert d_tue["business_destinations_count"] == 5
        assert d_tue["total_destinations_count"] == 12
        assert d_tue["available_cabins"] == ["ECONOMY", "BUSINESS"]

        # Tuesday 22:30Z = Wednesday 00:30 IST -> non-Tuesday, deal is None, latest_deal_date preserved
        r_wed = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24T22:30:00Z")
        assert r_wed.status_code == 200
        d_wed = r_wed.json()
        assert d_wed["is_tuesday"] is False
        assert d_wed["has_deal_for_today"] is False
        assert d_wed["deal"] is None
        assert d_wed["economy_destinations_count"] == 0
        assert d_wed["premium_destinations_count"] == 0
        assert d_wed["business_destinations_count"] == 0
        assert d_wed["total_destinations_count"] == 0
        assert d_wed["available_cabins"] == []
        assert d_wed["latest_deal_date"] == "2026-11-24"
        assert d_wed["next_tuesday_date"] == "2026-12-01"

        # Invalid as_of -> 422
        assert client.get("/api/v1/elal-tuesday-deal?as_of=not-a-date").status_code == 422

        # WAF payload -> 422 with WAF_BLOCKED
        r_waf = client.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={"raw_html": WAF_492_HTML, "ingestion_method": "browser_paste"},
        )
        assert r_waf.status_code == 422
        assert r_waf.json()["error_code"] == "WAF_BLOCKED"


def test_tuesday_deal_http_cors_and_no_store_headers() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "tuesday_cors.db"
        server = create_http_server(host="127.0.0.1", port=0, db_path=db_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(
                f"http://127.0.0.1:{port}/api/v1/elal-tuesday-deal?as_of=2026-11-24",
                timeout=5.0,
            ) as resp:
                assert resp.status == 200
                assert resp.headers.get("Access-Control-Allow-Origin") == "*"
                assert "no-store" in (resp.headers.get("Cache-Control") or "").lower()

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/elal-tuesday-deal/sync",
                data=json.dumps(
                    {
                        "raw_text": FIXTURE_24_11_2026_TEXT,
                        "ingestion_method": "browser_extension",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=5.0) as resp_post:
                assert resp_post.status == 200
                assert resp_post.headers.get("Access-Control-Allow-Origin") == "*"
                body = json.loads(resp_post.read().decode("utf-8"))
                assert body["periods_count"] == 3
                assert body["economy_destinations_count"] == 11
                assert body["premium_destinations_count"] == 0
                assert body["business_destinations_count"] == 5
                assert body["total_destinations_count"] == 12
                assert body["available_cabins"] == ["ECONOMY", "BUSINESS"]
        finally:
            server.shutdown()
            server.server_close()


def test_legacy_sqlite_row_backwards_compatibility() -> None:
    """Legacy SQLite row whose periods_json omits premium_destinations/business_destinations normalizes defensively."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "legacy_tuesday.db"
        client = VacationPlannerTestClient(db_path=db_path)

        legacy_periods = [
            {
                "start_date": "2026-12-20",
                "end_date": "2026-12-31",
                "label": "20.12.26-31.12.26",
                "economy_destinations": [
                    {
                        "city_he": "ורשה",
                        "city_en": "Warsaw",
                        "search_code": "WAW",
                        "airport_iatas": ["WAW"],
                        "matched": True,
                    },
                    {
                        "city_he": "לונדון",
                        "city_en": "London",
                        "search_code": "LON",
                        "airport_iatas": ["LHR", "LTN"],
                        "matched": True,
                    },
                ],
            }
        ]
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                INSERT INTO elal_tuesday_deals (
                    deal_date, discount_pct, headline_he, subtitle_he,
                    periods_json, source_url, ingestion_method
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "2026-11-17",
                    50,
                    "מחזיקי FLY CARD מקבלים יותר!",
                    "תקף לרכישה היום: 17.11.2026",
                    json.dumps(legacy_periods, ensure_ascii=False),
                    DEFAULT_TUESDAY_DEAL_URL,
                    "browser_extension",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        # 1. Direct repository read normalizes missing keys & computes available_cabins
        repo_deal = client.router.repository.get_elal_tuesday_deal("2026-11-17")
        assert repo_deal is not None
        assert repo_deal["available_cabins"] == ["ECONOMY"]
        assert len(repo_deal["periods"]) == 1
        p0 = repo_deal["periods"][0]
        assert [d["search_code"] for d in p0["economy_destinations"]] == ["WAW", "LON"]
        assert p0["premium_destinations"] == []
        assert p0["business_destinations"] == []

        # 2. REST API GET on that Tuesday (2026-11-17) returns clean Economy-only metrics
        resp = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-17")
        assert resp.status_code == 200
        body = resp.json()
        assert body["has_deal_for_today"] is True
        assert body["available_cabins"] == ["ECONOMY"]
        assert body["economy_destinations_count"] == 2
        assert body["premium_destinations_count"] == 0
        assert body["business_destinations_count"] == 0
        assert body["total_destinations_count"] == 2
        assert body["deal"]["available_cabins"] == ["ECONOMY"]
        assert body["deal"]["periods"][0]["premium_destinations"] == []
        assert body["deal"]["periods"][0]["business_destinations"] == []


def test_unmatched_city_case_insensitive_dedup_and_corrupted_sqlite_cabin_entries_regression() -> None:
    """Bug 2 regression: unmatched city dedup is case-insensitive across cabins, and corrupted non-dict/empty cabin list items in SQLite normalize cleanly."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "bug2_regression.db"
        client = VacationPlannerTestClient(db_path=db_path)

        # 1. Case-insensitive deduplication of unmatched city across ECONOMY & BUSINESS
        unmatched_text = (
            "תקף לרכישה היום: 24.11.2026\n"
            "20.12.26-31.12.26\n"
            "תיירים: AtlantisCity\n"
            "עסקים: atlantiscity\n"
        )
        r_sync = client.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={"raw_text": unmatched_text, "ingestion_method": "browser_paste"},
        )
        assert r_sync.status_code == 200
        d_sync = r_sync.json()
        assert d_sync["economy_destinations_count"] == 1
        assert d_sync["premium_destinations_count"] == 0
        assert d_sync["business_destinations_count"] == 1
        assert d_sync["total_destinations_count"] == 1
        assert d_sync["available_cabins"] == ["ECONOMY", "BUSINESS"]

        r_get = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24")
        assert r_get.status_code == 200
        d_get = r_get.json()
        assert d_get["economy_destinations_count"] == 1
        assert d_get["business_destinations_count"] == 1
        assert d_get["total_destinations_count"] == 1
        assert d_get["available_cabins"] == ["ECONOMY", "BUSINESS"]

        # 2. Legacy/corrupted SQLite row with premium_destinations: [None, {}, "bad"]
        corrupted_periods = [
            {
                "start_date": "2026-12-20",
                "end_date": "2026-12-31",
                "label": "20.12.26-31.12.26",
                "economy_destinations": [
                    {
                        "city_he": "ורשה",
                        "city_en": "Warsaw",
                        "search_code": "WAW",
                        "airport_iatas": ["WAW"],
                        "matched": True,
                    }
                ],
                "premium_destinations": [None, {}, "bad"],
            }
        ]
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                INSERT INTO elal_tuesday_deals (
                    deal_date, discount_pct, headline_he, subtitle_he,
                    periods_json, source_url, ingestion_method
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "2026-11-10",
                    50,
                    "מחזיקי FLY CARD מקבלים יותר!",
                    "תקף לרכישה היום: 10.11.2026",
                    json.dumps(corrupted_periods, ensure_ascii=False),
                    DEFAULT_TUESDAY_DEAL_URL,
                    "browser_extension",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        repo_deal = client.router.repository.get_elal_tuesday_deal("2026-11-10")
        assert repo_deal is not None
        assert repo_deal["available_cabins"] == ["ECONOMY"]
        p0 = repo_deal["periods"][0]
        assert [d["search_code"] for d in p0["economy_destinations"]] == ["WAW"]
        assert p0["premium_destinations"] == []
        assert p0["business_destinations"] == []

        r_corrupt = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-10")
        assert r_corrupt.status_code == 200
        b_corrupt = r_corrupt.json()
        assert b_corrupt["available_cabins"] == ["ECONOMY"]
        assert b_corrupt["economy_destinations_count"] == 1
        assert b_corrupt["premium_destinations_count"] == 0
        assert b_corrupt["business_destinations_count"] == 0
        assert b_corrupt["total_destinations_count"] == 1
        assert b_corrupt["deal"]["available_cabins"] == ["ECONOMY"]
        assert b_corrupt["deal"]["periods"][0]["premium_destinations"] == []


# ===========================================================================
# 4. Chrome Extension Manifest, V8 Compilation & Mock DOM Scan Tests
# ===========================================================================
def test_chrome_extension_manifest_v8_compile_and_mock_dom_scan() -> None:
    ext_dir = REPO_ROOT / "chrome_extension"
    manifest = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    matches_all = [
        (cs.get("matches", []), cs.get("js", []), cs.get("run_at"))
        for cs in manifest.get("content_scripts", [])
    ]
    assert any(
        "https://www.elal.com/rbddataclients*" in m and "content.js" in js
        for m, js, _ in matches_all
    )
    assert any(
        "https://www.elal.com/heb/frequentflyer/deals/weeklypoints*" in m
        and "https://www.elal.com/heb/frequentflyer/point_party*" in m
        and "tuesday_scanner.js" in js
        and run_at == "document_idle"
        for m, js, run_at in matches_all
    )

    bg_src = (ext_dir / "background.js").read_text(encoding="utf-8")
    content_src = (ext_dir / "content.js").read_text(encoding="utf-8")
    scanner_src = (ext_dir / "tuesday_scanner.js").read_text(encoding="utf-8")
    assert "SYNC_ELAL_ROWS" in bg_src
    assert "SYNC_TUESDAY_DEAL" in bg_src
    assert "/api/v1/elal-tuesday-deal/sync" in bg_src
    for field in (
        "premium_destinations_count",
        "business_destinations_count",
        "total_destinations_count",
        "available_cabins",
    ):
        assert field in bg_src, f"background.js missing multi-cabin response field {field!r}"

    with ChromeCDPSession(width=1024, height=700) as cdp:
        # 1. Verify strict V8 syntax compilation for all 3 extension scripts
        for fname, src in (
            ("background.js", bg_src),
            ("content.js", content_src),
            ("tuesday_scanner.js", scanner_src),
        ):
            res = cdp.call(
                "Runtime.compileScript",
                {"expression": src, "sourceURL": f"chrome-extension://{fname}", "persistScript": False},
            )
            assert "exceptionDetails" not in res, f"V8 compile error in {fname}: {res}"

        # 2. Execute tuesday_scanner.js on a mock DOM and verify multi-cabin preview & SYNC_TUESDAY_DEAL dispatch
        cdp.eval(
            f"""
            (() => {{
              window.__sentMessages = [];
              window.chrome = {{
                storage: {{
                  local: {{
                    get: (_k, cb) => cb({{ fvp_tuesday_server_url: 'http://127.0.0.1:9999' }}),
                    set: () => {{}}
                  }}
                }},
                runtime: {{
                  lastError: null,
                  sendMessage: (msg, cb) => {{
                    window.__sentMessages.push(msg);
                    cb({{
                      ok: true,
                      periods_count: 3,
                      economy_destinations_count: 11,
                      premium_destinations_count: 0,
                      business_destinations_count: 5,
                      total_destinations_count: 12,
                      available_cabins: ['ECONOMY', 'BUSINESS']
                    }});
                  }}
                }}
              }};
              document.body.innerHTML = '<main>' + {json.dumps(FIXTURE_24_11_2026_TEXT)} + '</main>';
            }})()
            """
        )
        cdp.eval(scanner_src)
        result = cdp.eval(
            """
            (async () => {
              const api = window.__FVP_TUESDAY_SCANNER__;
              api.mountWidget();
              const preview = api.extractPreviewFromText(api.readRenderedPageText());
              const syncRes = await api.scanAndSync({ auto: false });
              return {
                preview,
                syncRes,
                sentMessages: window.__sentMessages,
                pillMounted: Boolean(document.getElementById('fvp-tuesday-scanner-pill')),
                statusText: (document.getElementById('fvp-tuesday-status')?.textContent || '').trim(),
                previewText: (document.getElementById('fvp-tuesday-preview')?.textContent || '').trim(),
              };
            })()
            """
        )
        assert result["pillMounted"] is True
        preview = result["preview"]
        assert preview["periodsCount"] == 3
        assert preview["uniqueEconomyCitiesCount"] == 11
        assert preview["uniquePremiumCitiesCount"] == 0
        assert preview["uniqueBusinessCitiesCount"] == 5
        assert preview["uniqueTotalCitiesCount"] == 12
        assert preview["availableCabins"] == ["ECONOMY", "BUSINESS"]

        # Verify strict cabin isolation in preview periods (zero bleed; overlapping cities kept in both)
        p1, p2, p3 = preview["periods"]
        assert p1["economyCities"] == ["ורשה", "טירנה", "לונדון"]
        assert p1["premiumCities"] == []
        assert p1["businessCities"] == []
        assert "וינה" not in p2["economyCities"]
        assert p2["businessCities"] == ["בוקרשט", "וינה", "מדריד"]
        assert "סופיה" in p3["economyCities"] and "סופיה" in p3["businessCities"]
        assert "בוקרשט" in p3["economyCities"] and "בוקרשט" in p3["businessCities"]
        assert "פריז" not in p3["economyCities"] and "פריז" in p3["businessCities"]

        assert "12" in result["previewText"]
        assert result["syncRes"]["ok"] is True
        assert "12" in result["statusText"]
        assert len(result["sentMessages"]) == 1
        assert result["sentMessages"][0]["action"] == "SYNC_TUESDAY_DEAL"
        assert "20.12.26-31.12.26" in result["sentMessages"][0]["rawText"]

        # 3. Verify extension preview extractor also terminates slices at invalid/reversed dates (no bleed)
        bleed_check = cdp.eval(
            """
            (() => {
              const api = window.__FVP_TUESDAY_SCANNER__;
              return {
                invalidAfterValid: api.extractPreviewFromText(
                  '20.12.26-31.12.26\\nתיירים: ורשה, לונדון\\n01.02.27-29.02.27\\nתיירים: מדריד, ליסבון'
                ),
                reversedAfterValid: api.extractPreviewFromText(
                  '20.12.26-31.12.26\\nתיירים: ורשה, לונדון\\n31.12.26-20.12.26\\nתיירים: מדריד, ליסבון'
                )
              };
            })()
            """
        )
        assert bleed_check["invalidAfterValid"]["periodsCount"] == 1
        assert bleed_check["invalidAfterValid"]["periods"][0]["economyCities"] == ["ורשה", "לונדון"]
        assert bleed_check["reversedAfterValid"]["periodsCount"] == 1
        assert bleed_check["reversedAfterValid"]["periods"][0]["economyCities"] == ["ורשה", "לונדון"]


def test_chrome_and_ios_scanners_v8_compile_multi_cabin_and_parity() -> None:
    """Both Chrome extension & iOS Safari userscript compile cleanly in V8 and produce identical multi-cabin parses."""
    chrome_src = (REPO_ROOT / "chrome_extension/tuesday_scanner.js").read_text(encoding="utf-8")
    ios_src = (REPO_ROOT / "ios_safari_userscript/elal_bonus_sync.user.js").read_text(encoding="utf-8")

    # Static check: iOS userscript forwards new multi-cabin count fields & matches point_party
    assert "https://www.elal.com/heb/frequentflyer/point_party*" in ios_src
    for field in (
        "premium_destinations_count",
        "business_destinations_count",
        "total_destinations_count",
        "available_cabins",
    ):
        assert field in ios_src, f"iOS userscript missing multi-cabin response field {field!r}"

    cases: dict[str, str] = {
        "ref_multiline": FIXTURE_24_11_2026_TEXT,
        "ref_singleline": " ".join(FIXTURE_24_11_2026_TEXT.split()),
        "three_cabins_variants": FIXTURE_ALL_THREE_CABINS_TEXT,
        "three_cabins_singleline": " ".join(FIXTURE_ALL_THREE_CABINS_TEXT.split()),
        "business_only": "תקף לרכישה היום: 15.12.2026\n05.01.27-20.01.27\nעסקים: וינה, מדריד",
        "first_stop_and_url": (
            "10.01.27-20.01.27\n"
            "תיירים: ורשה\n"
            "עסקים: וינה\n"
            "ראשונה: לונדון, פריז\n"
            "רומא\n"
            "01.02.27-10.02.27\n"
            "Economy: Athens First Class: London Business: Madrid\n"
            "https://www.elal.com/promo\n"
            "סופיה"
        ),
        "first_only": "10.01.27-20.01.27\nראשונה: לונדון, פריז",
        "invalid_date_boundary": (
            "20.12.26-31.12.26\nתיירים: ורשה\nעסקים: וינה\n"
            "01.02.27-29.02.27\nעסקים: מדריד"
        ),
        "inline_disclaimer": (
            "10.01.27-20.01.27\n"
            "עסקים: וינה, מדריד להזמנת כרטיס לחצו כאן"
        ),
        "digit_adjacent_non_date": (
            "101.01.27-31.01.270\n"
            "עסקים: פריז\n"
            "20.12.26-31.12.26\n"
            "תיירים: ורשה"
        ),
    }

    with ChromeCDPSession(width=1024, height=700) as cdp:
        # 1. Strict V8 compile check for BOTH scripts
        for fname, src in (
            ("tuesday_scanner.js", chrome_src),
            ("elal_bonus_sync.user.js", ios_src),
        ):
            res = cdp.call(
                "Runtime.compileScript",
                {"expression": src, "sourceURL": f"userscript://{fname}", "persistScript": False},
            )
            assert "exceptionDetails" not in res, f"V8 compile error in {fname}: {res}"

        # 2. Load both scripts on clean DOM and evaluate identical inputs
        cdp.eval(chrome_src)
        cdp.eval(ios_src)
        parity_results = cdp.eval(
            f"""
            (() => {{
              const ch = window.__FVP_TUESDAY_SCANNER__;
              const ios = window.__FVP_IOS_TUESDAY_SCANNER__;
              if (!ch || !ch.extractPreviewFromText) throw new Error('Missing Chrome scanner hook');
              if (!ios || !ios.extractTuesdayPreviewFromText) throw new Error('Missing iOS scanner hook');
              const cases = {json.dumps(cases)};
              const out = {{}};
              for (const [k, txt] of Object.entries(cases)) {{
                out[k] = {{
                  chrome: ch.extractPreviewFromText(txt),
                  ios: ios.extractTuesdayPreviewFromText(txt),
                }};
              }}
              return out;
            }})()
            """
        )

        # Every case must match identically between Chrome extension and iOS Safari userscript
        for name, pair in parity_results.items():
            assert pair["chrome"] == pair["ios"], (
                f"Parser parity mismatch between Chrome and iOS on {name!r}:\n"
                f"chrome={pair['chrome']}\nios={pair['ios']}"
            )

        # Spot-check detailed expectations on key cases
        for ref_key in ("ref_multiline", "ref_singleline"):
            ref = parity_results[ref_key]["chrome"]
            assert ref["periodsCount"] == 3
            assert ref["uniqueEconomyCitiesCount"] == 11
            assert ref["uniquePremiumCitiesCount"] == 0
            assert ref["uniqueBusinessCitiesCount"] == 5
            assert ref["uniqueTotalCitiesCount"] == 12
            assert ref["availableCabins"] == ["ECONOMY", "BUSINESS"]

        for three_key in ("three_cabins_variants", "three_cabins_singleline"):
            three = parity_results[three_key]["chrome"]
            assert three["periodsCount"] == 2
            assert three["availableCabins"] == ["ECONOMY", "PREMIUM", "BUSINESS"]
            assert three["periods"][0]["economyCities"] == ["ורשה", "אתונה", "פריז"]
            assert three["periods"][0]["premiumCities"] == ["פריז", "טוקיו", "ניו יורק"]
            assert three["periods"][0]["businessCities"] == ["וינה", "ניו יורק"]
            assert three["periods"][1]["economyCities"] == ["London", "Rome"]
            assert three["periods"][1]["premiumCities"] == ["Bangkok", "Tokyo"]
            assert three["periods"][1]["businessCities"] == ["Madrid", "Vienna"]
            assert three["uniqueEconomyCitiesCount"] == 5
            assert three["uniquePremiumCitiesCount"] == 5
            assert three["uniqueBusinessCitiesCount"] == 4

        biz_only = parity_results["business_only"]["chrome"]
        assert biz_only["periodsCount"] == 1
        assert biz_only["uniqueEconomyCitiesCount"] == 0
        assert biz_only["uniqueBusinessCitiesCount"] == 2
        assert biz_only["uniqueTotalCitiesCount"] == 2
        assert biz_only["availableCabins"] == ["BUSINESS"]

        fsu = parity_results["first_stop_and_url"]["chrome"]
        assert fsu["periodsCount"] == 2
        assert fsu["periods"][0]["economyCities"] == ["ורשה"]
        assert fsu["periods"][0]["businessCities"] == ["וינה"]
        assert fsu["periods"][0]["premiumCities"] == []
        assert fsu["periods"][1]["economyCities"] == ["Athens"]
        assert fsu["periods"][1]["businessCities"] == ["Madrid"]
        assert fsu["periods"][1]["premiumCities"] == []

        first_only = parity_results["first_only"]["chrome"]
        assert first_only["periodsCount"] == 0
        assert first_only["uniqueTotalCitiesCount"] == 0
        assert first_only["availableCabins"] == []

        inv_bd = parity_results["invalid_date_boundary"]["chrome"]
        assert inv_bd["periodsCount"] == 1
        assert inv_bd["periods"][0]["economyCities"] == ["ורשה"]
        assert inv_bd["periods"][0]["businessCities"] == ["וינה"]

        inline_disc = parity_results["inline_disclaimer"]["chrome"]
        assert inline_disc["periodsCount"] == 1
        assert inline_disc["periods"][0]["businessCities"] == ["וינה", "מדריד"]
        assert inline_disc["uniqueBusinessCitiesCount"] == 2
        assert inline_disc["uniqueTotalCitiesCount"] == 2
        assert inline_disc["availableCabins"] == ["BUSINESS"]

        digit_adj = parity_results["digit_adjacent_non_date"]["chrome"]
        assert digit_adj["periodsCount"] == 1
        assert digit_adj["periods"][0]["label"] == "20.12.26-31.12.26"
        assert digit_adj["periods"][0]["economyCities"] == ["ורשה"]
        assert digit_adj["periods"][0]["businessCities"] == []
        assert digit_adj["uniqueEconomyCitiesCount"] == 1
        assert digit_adj["uniqueTotalCitiesCount"] == 1
        assert digit_adj["availableCabins"] == ["ECONOMY"]

        # Verify both scanners match weeklypoints AND point_party URLs
        url_check = cdp.eval(
            """
            (() => {
              const chRe = window.__FVP_TUESDAY_SCANNER__.TUESDAY_URL_RE;
              const urls = [
                'https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points',
                'https://www.elal.com/heb/frequentflyer/point_party',
                'https://www.elal.com/heb/frequentflyer/point_party?utm_source=test'
              ];
              return urls.map((u) => chRe.test(u));
            })()
            """
        )
        assert url_check == [True, True, True]
        assert "tuesdayWidgetClosedByUser" in ios_src
        assert "document.documentElement" in ios_src
        assert "userClosedWidget" in chrome_src
        assert "document.documentElement" in chrome_src


def test_stale_date_paste_shows_date_mismatch_notice_in_browser() -> None:
    """Admin-only paste/refresh gating (R3) + pasting an older Tuesday's deal text shows explicit date-mismatch notice."""
    with M7TestEnv() as env:
        admin, _ = env.make_admin_client()
        regular, _ = env.make_user_client("regular.paste@gmail.com")
        seed_resp = admin.post(
            "/api/v1/elal-tuesday-deal/sync",
            json={
                "deal_date": "2026-12-01",
                "raw_text": "20.12.26-31.12.26\nתיירים: ורשה, לונדון",
                "ingestion_method": "browser_extension",
            },
        )
        assert seed_resp.status_code == 200
        base_url, _ = env.start_live_server()
        with ChromeCDPSession(width=1280, height=840) as browser:
            # 1. Guest MUST NOT see admin paste/refresh controls
            browser.navigate(f"{base_url}/?as_of=2026-12-01")
            browser.wait_until(
                "(() => { const s = document.getElementById('tuesday-deal-strip'); "
                "return Boolean(s && s.getAttribute('data-tuesday-state') === 'active'); })()",
                "Tuesday active strip ready for guest on 2026-12-01",
                timeout_ms=15000,
            )
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday modal visible for guest",
                timeout_ms=10000,
            )
            guest_admin_tools = browser.eval(
                """
                (() => ({
                  pasteDetails: document.querySelector('.tuesday-paste-details'),
                  pasteInput: document.getElementById('input-tuesday-paste'),
                  refreshBtn: document.getElementById('btn-tuesday-refresh')
                }))()
                """
            )
            assert guest_admin_tools["pasteDetails"] is None
            assert guest_admin_tools["pasteInput"] is None
            assert guest_admin_tools["refreshBtn"] is None

            # 2. Regular authenticated user MUST NOT see admin paste/refresh controls
            browser.inject_session_cookie(base_url, regular)
            browser.navigate(f"{base_url}/?as_of=2026-12-01")
            browser.wait_until(
                "(() => { const s = document.getElementById('tuesday-deal-strip'); "
                "return Boolean(s && s.getAttribute('data-tuesday-state') === 'active'); })()",
                "Tuesday active strip ready for regular user",
                timeout_ms=15000,
            )
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal')",
                "Tuesday modal visible for regular user",
                timeout_ms=10000,
            )
            regular_admin_tools = browser.eval(
                """
                (() => ({
                  pasteDetails: document.querySelector('.tuesday-paste-details'),
                  pasteInput: document.getElementById('input-tuesday-paste'),
                  refreshBtn: document.getElementById('btn-tuesday-refresh')
                }))()
                """
            )
            assert regular_admin_tools["pasteDetails"] is None
            assert regular_admin_tools["pasteInput"] is None
            assert regular_admin_tools["refreshBtn"] is None

            # 3. Admin sees paste/refresh tools and stale-date paste shows mismatch error
            browser.inject_session_cookie(base_url, admin)
            browser.navigate(f"{base_url}/?as_of=2026-12-01")
            browser.wait_until(
                "(() => { const s = document.getElementById('tuesday-deal-strip'); "
                "return Boolean(s && s.getAttribute('data-tuesday-state') === 'active'); })()",
                "Tuesday active strip ready for admin on 2026-12-01",
                timeout_ms=15000,
            )
            browser.real_click("#btn-tuesday-deal", after_ms=300)
            browser.wait_until(
                "window.__fvpTest.vis('#tuesday-deal-modal') && Boolean(document.querySelector('#tuesday-deal-modal details.tuesday-paste-details'))",
                "Tuesday modal & admin paste details visible",
                timeout_ms=10000,
            )
            browser.eval(
                "(() => { const d = document.querySelector('#tuesday-deal-modal details.tuesday-paste-details'); if (d) d.open = true; })()"
            )
            browser.wait_until(
                "window.__fvpTest.vis('#input-tuesday-paste')",
                "Tuesday paste form visible for admin",
                timeout_ms=10000,
            )
            browser.eval(
                f"""
                (() => {{
                  const ta = document.getElementById('input-tuesday-paste');
                  ta.value = {json.dumps(FIXTURE_24_11_2026_TEXT)};
                  ta.dispatchEvent(new Event('input', {{ bubbles: true }}));
                }})()
                """
            )
            browser.real_click("#btn-tuesday-paste-submit", after_ms=500)
            browser.wait_until(
                "(() => { const f = document.getElementById('tuesday-paste-feedback'); "
                "return Boolean(f && f.textContent.includes('24.11.2026')); })()",
                "Stale-date mismatch feedback rendered",
                timeout_ms=10000,
            )
            fb = browser.eval(
                """
                (() => {
                  const f = document.getElementById('tuesday-paste-feedback');
                  return {
                    text: f ? f.textContent.trim() : '',
                    isError: Boolean(f && f.classList.contains('is-error')),
                    isOk: Boolean(f && f.classList.contains('is-ok'))
                  };
                })()
                """
            )
            assert fb["isError"] is True
            assert fb["isOk"] is False
            assert "24.11.2026" in fb["text"]
            assert "01.12.2026" in fb["text"]
            assert browser.js_errors() == []


# ===========================================================================
# 5. Static Repo Invariants (Schema Parity, CSS, Forbidden Strings, Leaf Parity)
# ===========================================================================
def test_static_repo_invariants_schema_css_copy_and_i18n_leaves() -> None:
    # Schema byte-for-byte parity
    s1 = (REPO_ROOT / "backend/app/storage_cache/schema.sql").read_bytes()
    s2 = (REPO_ROOT / "backend/app/db/schema.sql").read_bytes()
    assert s1 == s2

    # app.css hard invariants
    css = (REPO_ROOT / "frontend/src/styles/app.css").read_text(encoding="utf-8")
    assert re.findall(r"(?i)(left|right|ellipsis)", css) == []
    assert re.findall(r"@media[^{]*max-width", css, re.I) == []
    min_widths = [int(m) for m in re.findall(r"@media\s*\(\s*min-width\s*:\s*(\d+)px\s*\)", css)]
    assert min_widths == [560, 640, 768, 900, 1024, 1180, 1260, 1280, 1360, 1440]
    ds_sels = {m.group(0).strip() for m in re.finditer(r"[^\n{};]*dashboard-shell[^\n{};]*", css)}
    assert ds_sels == {".dashboard-shell"}

    # 5 client assets forbidden tokens
    for rel in (
        "frontend/index.html",
        "frontend/src/app.js",
        "frontend/src/styles/app.css",
        "frontend/src/types/domain.ts",
        "frontend/public/manifest.webmanifest",
    ):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])", txt)
        assert not re.search(r"(?<![א-ת])יוני(?![א-ת])", txt)
        for tok in ("yoni", "budovsky", "בודובסקי", "חיסכון", "נקודות:"):
            assert tok.lower() not in txt.lower(), f"Forbidden {tok!r} in {rel}"

    # Verify [data-he][data-en] strict leaf-node & parity rule in index.html
    class _LeafChecker(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.stack: list[dict[str, Any]] = []
            self.violations: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = dict(attrs)
            if self.stack and self.stack[-1]["has_i18n"]:
                self.violations.append(
                    f"Element <{self.stack[-1]['tag']} id={self.stack[-1]['id']}> has child <{tag}>"
                )
            has_he = "data-he" in attr_map
            has_en = "data-en" in attr_map
            if has_he != has_en:
                self.violations.append(f"Unpaired data-he/data-en on <{tag} id={attr_map.get('id')}>")
            has_ahe = "data-aria-he" in attr_map
            has_aen = "data-aria-en" in attr_map
            if has_ahe != has_aen:
                self.violations.append(f"Unpaired data-aria-he/en on <{tag} id={attr_map.get('id')}>")
            void_tags = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
            if tag.lower() not in void_tags:
                self.stack.append({"tag": tag, "id": attr_map.get("id"), "has_i18n": has_he or has_en})

        def handle_endtag(self, tag: str) -> None:
            if self.stack and self.stack[-1]["tag"] == tag:
                self.stack.pop()

    checker = _LeafChecker()
    checker.feed((REPO_ROOT / "frontend/index.html").read_text(encoding="utf-8"))
    assert checker.violations == [], f"index.html i18n violations: {checker.violations}"


def test_admin_tuesday_deal_feature_toggle_api_and_auth() -> None:
    """Admin toggle persists in SQLite, enforces admin auth + CSRF, and controls should_show_banner cleanly."""
    with M7TestEnv() as env:
        guest = env.make_guest_client()
        regular, _ = env.make_user_client("regular.tue@gmail.com")
        admin, _ = env.make_admin_client()

        # Unauthenticated & non-admin denied
        assert guest.get("/api/v1/admin/tuesday-deal-feature").status_code == 401
        assert guest.post("/api/v1/admin/tuesday-deal-feature", json={"enabled": False}).status_code == 401
        assert regular.get("/api/v1/admin/tuesday-deal-feature").status_code == 403
        assert regular.post("/api/v1/admin/tuesday-deal-feature", json={"enabled": False}).status_code == 403

        # Sync a Tuesday deal for 2026-11-24
        assert (
            guest.post(
                "/api/v1/elal-tuesday-deal/sync",
                json={"raw_text": FIXTURE_24_11_2026_TEXT, "ingestion_method": "browser_extension"},
            ).status_code
            == 200
        )

        # Default: enabled=True -> visible on synced Tuesday, hidden on non-Tuesday & unsynced Tuesday
        st_tue = guest.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24").json()
        assert st_tue["feature_enabled"] is True
        assert st_tue["should_show_banner"] is True
        assert st_tue["deal"] is not None

        st_mon = guest.get("/api/v1/elal-tuesday-deal?as_of=2026-11-23").json()
        assert st_mon["feature_enabled"] is True
        assert st_mon["should_show_banner"] is False

        st_unsynced_tue = guest.get("/api/v1/elal-tuesday-deal?as_of=2026-12-01").json()
        assert st_unsynced_tue["feature_enabled"] is True
        assert st_unsynced_tue["has_deal_for_today"] is False
        assert st_unsynced_tue["should_show_banner"] is False

        # Non-bool payload rejected with 422
        bad = admin.post("/api/v1/admin/tuesday-deal-feature", json={"enabled": "no"})
        assert bad.status_code == 422

        # Admin disables feature -> persists & hides banner + deal on synced Tuesday
        off_resp = admin.post("/api/v1/admin/tuesday-deal-feature?as_of=2026-11-24", json={"enabled": False})
        assert off_resp.status_code == 200
        off_data = off_resp.json()
        assert off_data["feature_enabled"] is False
        assert off_data["should_show_banner"] is False
        assert off_data["latest_deal_date"] == "2026-11-24"  # Sentinel config row never pollutes latest deal

        st_tue_off = guest.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24").json()
        assert st_tue_off["feature_enabled"] is False
        assert st_tue_off["should_show_banner"] is False
        assert st_tue_off["deal"] is None
        assert st_tue_off["latest_deal_date"] == "2026-11-24"

        # Admin re-enables feature -> immediately active again
        on_resp = admin.post("/api/v1/admin/tuesday-deal-feature?as_of=2026-11-24", json={"enabled": True})
        assert on_resp.status_code == 200
        assert on_resp.json()["feature_enabled"] is True
        assert on_resp.json()["should_show_banner"] is True

        st_tue_on = guest.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24").json()
        assert st_tue_on["feature_enabled"] is True
        assert st_tue_on["should_show_banner"] is True
        assert st_tue_on["deal"] is not None


def test_parser_blocks_elal_ui_filter_sort_and_card_header_leakage() -> None:
    """Regression: El Al filter/sort UI controls after the last period MUST NOT leak as destinations."""
    multiline_text = """
    תקף לרכישה היום: 08.12.2026
    תקופות המראה:

    01.03.27-24.03.27
    תיירים: בוקרשט, לרנקה, סופיה, קישינב, מדריד
    הצג הכול
    תיירים
    עסקים
    מיון לפי
    פופולאריות
    מחלקת תיירים - ינואר 2027
    """
    singleline_text = " ".join(multiline_text.split())
    html_text = """
    <main>
      <p>תקף לרכישה היום: 08.12.2026</p>
      <div class="period">
        <h3>01.03.27-24.03.27</h3>
        <p>תיירים: בוקרשט, לרנקה, סופיה, קישינב, מדריד</p>
      </div>
      <div class="filters">
        <button>הצג הכול</button>
        <button>תיירים</button>
        <button>עסקים</button>
        <span>מיון לפי</span>
        <span>פופולאריות</span>
        <h4>מחלקת תיירים - ינואר 2027</h4>
      </div>
    </main>
    """

    for kwargs in (
        {"raw_text": multiline_text},
        {"raw_text": singleline_text},
        {"raw_html": html_text},
    ):
        parsed = parse_tuesday_deal_content(**kwargs, ingestion_method="browser_extension")
        assert len(parsed["periods"]) == 1
        econ = parsed["periods"][0]["economy_destinations"]
        assert [d["search_code"] for d in econ] == ["OTP", "LCA", "SOF", "RMO", "MAD"]
        assert all(d["matched"] is True for d in econ)
        assert parsed["periods"][0]["business_destinations"] == []
        assert parsed["periods"][0]["premium_destinations"] == []
        assert parsed["available_cabins"] == ["ECONOMY"]


def test_saved_deal_sanitizes_legacy_ui_noise_while_preserving_unmatched_cities() -> None:
    """Legacy persisted rows with leaked El Al UI tokens are sanitized on read; real unmatched cities stay."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "test.db"
        repo = SQLiteRepository(db_path)
        repo.init_schema()
        from backend.app.tuesday_deal_service import TuesdayDealService

        svc = TuesdayDealService(repo)
        # Simulate a legacy row persisted before the parser fix
        repo.upsert_elal_tuesday_deal(
            {
                "deal_date": "2026-12-08",
                "discount_pct": 50,
                "headline_he": "50% הנחה",
                "subtitle_he": "",
                "periods": [
                    {
                        "start_date": "2027-03-01",
                        "end_date": "2027-03-24",
                        "label": "01.03.27-24.03.27",
                        "economy_destinations": [
                            {"city_he": "בוקרשט", "city_en": "Bucharest", "search_code": "OTP", "airport_iatas": ["OTP"], "matched": True},
                            {"city_he": "רייקיאוויק", "city_en": "רייקיאוויק", "search_code": None, "airport_iatas": [], "matched": False},
                            {"city_he": "הצג הכול", "city_en": "הצג הכול", "search_code": None, "airport_iatas": [], "matched": False},
                            {"city_he": "תיירים", "city_en": "תיירים", "search_code": None, "airport_iatas": [], "matched": False},
                            {"city_he": "עסקים", "city_en": "עסקים", "search_code": None, "airport_iatas": [], "matched": False},
                            {"city_he": "מיון לפי", "city_en": "מיון לפי", "search_code": None, "airport_iatas": [], "matched": False},
                            {"city_he": "פופולאריות", "city_en": "פופולאריות", "search_code": None, "airport_iatas": [], "matched": False},
                            {"city_he": "מחלקת תיירים - ינואר 2027", "city_en": "מחלקת תיירים - ינואר 2027", "search_code": None, "airport_iatas": [], "matched": False},
                        ],
                        "premium_destinations": [],
                        "business_destinations": [],
                    }
                ],
                "available_cabins": ["ECONOMY"],
                "source_url": DEFAULT_TUESDAY_DEAL_URL,
                "ingestion_method": "browser_extension",
                "raw_text_sha256": None,
            }
        )

        status = svc.get_tuesday_deal_status(as_of="2026-12-08")
        assert status["deal"] is not None
        econ = status["deal"]["periods"][0]["economy_destinations"]
        assert [d["city_he"] for d in econ] == ["בוקרשט", "רייקיאוויק"]
        assert status["economy_destinations_count"] == 2
        assert status["total_destinations_count"] == 2


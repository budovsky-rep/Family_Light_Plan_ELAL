"""Comprehensive unit, API, timezone, parser, Chrome extension & invariant tests for
the El Al Tuesday 50% Points Deal feature (`elal_tuesday_deals`).

Zero live network requests to `elal.com`; isolated temporary SQLite databases only.
"""

from __future__ import annotations

import json
import pathlib
import re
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

    # All 11 unique cities are matched with accurate metro expansion
    all_dests = {
        d["search_code"]: d
        for p in parsed["periods"]
        for d in p["economy_destinations"]
    }
    assert len(all_dests) == 11
    assert all(d["matched"] is True for d in all_dests.values())
    assert all_dests["LON"]["airport_iatas"] == ["LHR", "LTN"]
    assert all_dests["PAR"]["airport_iatas"] == ["CDG"]
    assert all_dests["TIA"]["city_he"] == "טירנה"
    assert all_dests["SZG"]["city_he"] == "זלצבורג"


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

    p1_dests = parsed["periods"][0]["economy_destinations"]
    assert [d["search_code"] for d in p1_dests] == ["ATH", "ROM", None]
    assert p1_dests[2]["city_he"] == "רייקיאוויק"
    assert p1_dests[2]["matched"] is False
    assert p1_dests[2]["airport_iatas"] == []

    p2_dests = parsed["periods"][1]["economy_destinations"]
    assert [d["search_code"] for d in p2_dests] == ["WAW", "PAR"]
    assert "VIE" not in [d["search_code"] for d in p2_dests]
    assert "MAD" not in [d["search_code"] for d in p2_dests]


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
        assert health["tables_count"] == 17
        assert "elal_tuesday_deals" in client.router.repository.list_tables()

        # Unloaded Tuesday returns is_tuesday=True, has_deal_for_today=False, deal=None
        r_empty = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24")
        assert r_empty.status_code == 200
        assert "no-store" in r_empty.headers.get("Cache-Control", "").lower()
        d_empty = r_empty.json()
        assert d_empty["is_tuesday"] is True
        assert d_empty["has_deal_for_today"] is False
        assert d_empty["deal"] is None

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

        # Monday 22:30Z = Tuesday 00:30 IST -> returns today's loaded deal
        r_tue = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-23T22:30:00Z")
        assert r_tue.status_code == 200
        d_tue = r_tue.json()
        assert d_tue["is_tuesday"] is True
        assert d_tue["has_deal_for_today"] is True
        assert d_tue["deal"]["deal_date"] == "2026-11-24"
        assert len(d_tue["deal"]["periods"]) == 3

        # Tuesday 22:30Z = Wednesday 00:30 IST -> non-Tuesday, deal is None, latest_deal_date preserved
        r_wed = client.get("/api/v1/elal-tuesday-deal?as_of=2026-11-24T22:30:00Z")
        assert r_wed.status_code == 200
        d_wed = r_wed.json()
        assert d_wed["is_tuesday"] is False
        assert d_wed["has_deal_for_today"] is False
        assert d_wed["deal"] is None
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
        finally:
            server.shutdown()
            server.server_close()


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

        # 2. Execute tuesday_scanner.js on a mock DOM and verify Economy-only preview & SYNC_TUESDAY_DEAL dispatch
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
                    cb({{ ok: true, periods_count: 3, economy_destinations_count: 11 }});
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
                pillMounted: Boolean(document.getElementById('fvp-tuesday-scanner-pill'))
              };
            })()
            """
        )
        assert result["pillMounted"] is True
        assert result["preview"]["periodsCount"] == 3
        assert result["preview"]["uniqueEconomyCitiesCount"] == 11
        # Verify Business-only city ("וינה") is NOT in any period's Economy preview
        all_preview_cities = [
            c
            for p in result["preview"]["periods"]
            for c in p["economyCities"]
        ]
        assert "וינה" not in all_preview_cities
        assert result["syncRes"]["ok"] is True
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

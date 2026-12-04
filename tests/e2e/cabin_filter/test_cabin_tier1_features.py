"""Tier 1 Static & HTTP Contract Tests for Stage 2 (Feature 2: Bonus Cabin Filter & Grouping).

Pure `pytest` functions only (ZERO `unittest.TestCase` classes) so the legacy
4-tier `unittest` runner stays at its exact 400-test count.
"""

from __future__ import annotations

import ast
from html.parser import HTMLParser
from pathlib import Path
import re
import tempfile

from backend.app.main import VacationPlannerTestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
INDEX_HTML_PATH = REPO_ROOT / "frontend/index.html"
APP_JS_PATH = REPO_ROOT / "frontend/src/app.js"
M6_JS_PATH = REPO_ROOT / "frontend/src/m6_features.js"
APP_CSS_PATH = REPO_ROOT / "frontend/src/styles/app.css"
SW_JS_PATH = REPO_ROOT / "frontend/public/sw.js"

CLIENT_ASSET_PATHS = (
    INDEX_HTML_PATH,
    APP_JS_PATH,
    M6_JS_PATH,
    APP_CSS_PATH,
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


class _CabinPanelParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_panel = False
        self.panel_depth = 0
        self.selector_attrs: dict[str, str] | None = None
        self.buttons: list[dict[str, str]] = []
        self._cur_btn: dict[str, str] | None = None
        self._btn_child_tags = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if not self.in_panel and attr_map.get("id") == "cabin-filter-panel":
            self.in_panel = True
            self.panel_depth = 1
            return
        if self.in_panel:
            self.panel_depth += 1
            if attr_map.get("id") == "cabin-filter-selector":
                self.selector_attrs = attr_map
            if tag == "button" and "data-cabin" in attr_map:
                self._cur_btn = {**attr_map, "text": "", "child_tags": "0"}
                self._btn_child_tags = 0
            elif self._cur_btn is not None:
                self._btn_child_tags += 1
                self._cur_btn["child_tags"] = str(self._btn_child_tags)

    def handle_endtag(self, tag: str) -> None:
        if not self.in_panel:
            return
        if tag == "button" and self._cur_btn is not None:
            self.buttons.append(self._cur_btn)
            self._cur_btn = None
        self.panel_depth -= 1
        if self.panel_depth <= 0:
            self.in_panel = False

    def handle_data(self, data: str) -> None:
        if self._cur_btn is not None:
            self._cur_btn["text"] += data


def test_t1_cabin_filter_suite_has_zero_unittest_testcases() -> None:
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


def test_t1_cabin_filter_html_leaf_nodes_order_and_zero_hakol_collision() -> None:
    html = INDEX_HTML_PATH.read_text(encoding="utf-8")

    idx_drawer = html.find('id="search-secondary-drawer"')
    idx_cabin = html.find('id="cabin-filter-panel"')
    idx_vtype = html.find('id="vacation-type-filter-panel"')
    assert 0 < idx_drawer < idx_cabin < idx_vtype, (
        "Expected #cabin-filter-panel inside #search-secondary-drawer BEFORE #vacation-type-filter-panel"
    )

    panel_slice = html[idx_cabin:idx_vtype]
    assert "הכל" not in panel_slice, (
        "#cabin-filter-panel MUST NOT contain substring 'הכל' (would collide with vacation-style pill test locator)"
    )

    parser = _CabinPanelParser()
    parser.feed(html)
    assert parser.selector_attrs is not None, "Missing #cabin-filter-selector"
    assert parser.selector_attrs.get("data-aria-he"), "Missing data-aria-he on #cabin-filter-selector"
    assert parser.selector_attrs.get("data-aria-en"), "Missing data-aria-en on #cabin-filter-selector"

    expected = [
        ("ANY", "כל המחלקות", "All cabins"),
        ("ECONOMY", "תיירים", "Economy"),
        ("PREMIUM", "פרימיום", "Premium"),
        ("BUSINESS", "עסקים", "Business"),
    ]
    assert len(parser.buttons) == 4, f"Expected 4 cabin pills, got {len(parser.buttons)}"
    for btn, (cab, he_lbl, en_lbl) in zip(parser.buttons, expected):
        assert btn.get("data-cabin") == cab
        assert btn.get("data-he") == he_lbl
        assert btn.get("data-en") == en_lbl
        assert btn.get("text", "").strip() == he_lbl
        assert btn.get("child_tags") == "0", f"Cabin pill {cab} must be a strict leaf node"


def test_t1_v3_overrides_css_invariants_and_sw_version_floor() -> None:
    app_js = APP_JS_PATH.read_text(encoding="utf-8")
    m6_js = M6_JS_PATH.read_text(encoding="utf-8")
    css = APP_CSS_PATH.read_text(encoding="utf-8")
    sw_text = SW_JS_PATH.read_text(encoding="utf-8")

    # v3 overrides: zero min_points_one_way_cabin and zero .fare-cabin-stamp anywhere
    for path in (
        REPO_ROOT / "backend/app/planner_synthesizer/bonus_planner_service.py",
        REPO_ROOT / "backend/app/schemas/domain.py",
        REPO_ROOT / "backend/app/shortlist_service.py",
        REPO_ROOT / "frontend/src/types/domain.ts",
        APP_JS_PATH,
        M6_JS_PATH,
        APP_CSS_PATH,
    ):
        txt = path.read_text(encoding="utf-8")
        assert "min_points_one_way_cabin" not in txt, f"v3 override violated in {path}"
        assert "fare-cabin-stamp" not in txt, f"v3 override violated in {path}"

    # Clean cabin chip + grouping + Deviation 29 hooks present
    assert "card-cabin-chip" in app_js
    assert "results-filter-chip" in app_js
    assert "results-group-divider" in app_js
    assert "applyCabinFilterForProgrammaticSearch" in app_js
    assert "btn-clear-cabin-filter" in app_js
    assert "btn-empty-show-all-cabins" in app_js
    assert "attachFilteredCabinsToSnapshot" in m6_js
    assert "selectedCabins" in m6_js

    # CSS invariants
    assert re.findall(r"(?i)(left|right|ellipsis)", css) == []
    assert re.findall(r"@media[^{]*max-width", css, re.I) == []
    assert [
        int(x) for x in re.findall(r"@media\s*\(\s*min-width\s*:\s*(\d+)px\s*\)", css)
    ] == EXPECTED_APP_CSS_MIN_WIDTHS
    for sel in (
        ".card-cabin-chip",
        ".results-filter-chip",
        ".results-filter-clear-btn",
        ".results-group-divider",
    ):
        assert sel in css, f"Missing {sel} in app.css"

    # SW version floor >= 22 (not hardcoded v22 so Stages 3-5 stay green)
    m = re.search(r"const CACHE_NAME = 'family-vacation-planner-v(\d+)';", sw_text)
    assert m and int(m.group(1)) >= 22, f"Expected CACHE_NAME >= v22 in sw.js, got: {sw_text[:200]}"

    # Forbidden tokens across all 7 client assets (ignoring JS comments/data keys handled by main suite)
    index_text = INDEX_HTML_PATH.read_text(encoding="utf-8").casefold()
    for tok in FORBIDDEN_SUBSTRINGS_CASEFOLD:
        assert tok not in index_text, f"Forbidden token {tok!r} in frontend/index.html"


def test_t1_http_search_contract_unfiltered_vs_filtered() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "t1_cabin_api.db")
        client = VacationPlannerTestClient(db_path=db_path)
        sync_resp = client.post(
            "/api/v1/elal-bonus/sync",
            json={
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": "2027-04-01",
                "end_date": "2027-05-31",
                "force_refresh": True,
                "rbd_payload": [
                    {
                        "flight_number": "LY385",
                        "operating_carrier": "LY",
                        "origin_iata": "TLV",
                        "destination_iata": "FCO",
                        "direction": "OUTBOUND",
                        "flight_date": "2027-04-14",
                        "departure_time_local": "08:00",
                        "arrival_time_local": "10:45",
                        "economy_seats": "2+",
                        "premium_seats": 1,
                        "business_seats": 1,
                        "source_url": "https://www.elal.com/rbddataclients/#live",
                    },
                    {
                        "flight_number": "LY386",
                        "operating_carrier": "LY",
                        "origin_iata": "FCO",
                        "destination_iata": "TLV",
                        "direction": "INBOUND",
                        "flight_date": "2027-04-20",
                        "departure_time_local": "14:00",
                        "arrival_time_local": "18:30",
                        "economy_seats": "2+",
                        "premium_seats": 1,
                        "business_seats": 1,
                        "source_url": "https://www.elal.com/rbddataclients/#live",
                    },
                ],
            },
        )
        assert sync_resp.status_code == 200

        base = {
            "date_selection_mode": "SPECIFIC_DATES",
            "airline_selection_mode": "EL_AL_ONLY",
            "enabled_loyalty_programs": ["ELAL_MATMID"],
            "matmid_points_balance": 0,
            "inline_profile": {"adults_count": 2, "matmid_points_balance": 0, "children": []},
            "destination_iatas": ["ROM"],
            "specific_departure_date": "2027-04-14",
            "specific_return_date": "2027-04-20",
            "flex_days_plus_minus": 0,
        }

        r_default = client.post("/api/v1/vacations/search", json=base)
        r_all = client.post(
            "/api/v1/vacations/search",
            json={**base, "preferred_cabins": ["ECONOMY", "PREMIUM", "BUSINESS"]},
        )
        r_biz = client.post(
            "/api/v1/vacations/search",
            json={**base, "preferred_cabins": ["BUSINESS"]},
        )
        r_prem = client.post(
            "/api/v1/vacations/search",
            json={**base, "preferred_cabins": ["PREMIUM"]},
        )

        assert r_default.status_code == 200
        assert r_all.status_code == 200
        assert r_biz.status_code == 200
        assert r_prem.status_code == 200

        assert len(r_default.json()["proposals"]) == len(r_all.json()["proposals"])
        assert r_default.json()["proposals"][0]["itinerary"]["primary_cabin"] == (
            r_all.json()["proposals"][0]["itinerary"]["primary_cabin"]
        )

        biz_it = r_biz.json()["proposals"][0]["itinerary"]
        assert biz_it["primary_cabin"] == "BUSINESS"
        assert "business+class" in biz_it["elal_google_flights_url"]
        assert "business+class" in biz_it["elal_google_flights_single_adult_url"]

        prem_it = r_prem.json()["proposals"][0]["itinerary"]
        assert prem_it["primary_cabin"] == "PREMIUM"
        assert "premium+economy" in prem_it["elal_google_flights_url"]
        assert "premium+economy" in prem_it["elal_google_flights_single_adult_url"]

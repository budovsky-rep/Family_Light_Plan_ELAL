"""Black-Box Acceptance & Regression Tests: Branded Newsletter Engine & Admin Control Tower Settings.

Covers SPEC.md §8.2 and ORIGINAL_REQUEST.md invariants:
1. Distance-matched ideal vacation band (`resolve_ideal_nights_band`) & `IdealVacationSelector`
   (long-haul >= 8 nights hard floor & weekend exclusion, short/mid-haul bands, LHR weekend exclusion,
   Yom Kippur strict exclusion, Israeli workday efficiency ranking, Tuesday per-period per-cabin clamping).
2. Draft generation for all 5 broadcast campaigns + 3-step automated onboarding drip
   (Day-0 DB-only signup enrollment with zero sync SMTP, quiet-hours gate, Day-3 alert skip,
   Day-7 bridge completion, and 7-day onboarding grace skipping non-Tuesday broadcasts).
3. Rigid UTM matrix across all 8 campaign types & locked non-trip CTA targets + trip deep links.
4. Golden Hour & Riviera Blue brand/design invariants, copy guardrails, and strict HTML/XSS escaping.
5. Opt-In & RFC 8058 One-Click Unsubscribe isolation (read-only GET + security headers, real HTTP
   `Content-Type: text/plain` & form POST, Bonus Hunter untouched, invalid/wrong-purpose 404).
6. Quota, idempotency & anti-fatigue (CAS 409 conflict, PARTIAL resume retrying only SKIPPED_QUOTA,
   weekly frequency cap, locked daily Resend quota formula in both reserve-dominant and alert-dominant
   regimes for both broadcasts and onboarding, cross-campaign one-time `opt_in_invite` dedupe,
   and test-email isolation).
7. Admin settings & exclusion integration (401/403/CSRF, 422 validation bounds, server-persisted
   `analytics_default_exclude_admin` + `analytics_extra_excluded_emails` filtering BOTH analytics
   and `/api/v1/demand/heatmap` with immediate cache invalidation, plus schema.sql byte parity).
8. Consumer & Admin UI static contract tests (`#marketing-optin-banner`, `#input-marketing-opt-in`,
   `#atc-tab-mailing`, `#atc-tab-settings`, `previewFrame.srcdoc`, BiDi `app.css` regex).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import threading
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from backend.app.auth_service import (
    build_unsigned_or_hs256_jwt_for_test,
    pkce_s256_challenge,
    sha256_hex,
)
from backend.app.email_templates import (
    CAMPAIGN_UTM_MEDIUM,
    build_email_utm_url,
    render_campaign_email,
)
from backend.app.main import VacationPlannerTestClient, create_http_server
from backend.app.newsletter_service import (
    IdealVacationSelector,
    NewsletterError,
    _ONBOARDING_STEPS,
    resolve_ideal_nights_band,
)
from backend.app.share_email_service import ShareEmailError
from backend.app.storage_cache.repository import SQLiteRepository


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ADMIN_EMAIL = "admin.owner@gmail.com"
BASE_URL = "https://bonusflights.co.il"

_FORBIDDEN_HEX_RE = re.compile(
    r"(?i)#1452A6|#0E3D7E|#F27D65|#062C3A|#0B5D69|#138D97|#0E7480|--thai-|brand-wordmark-cap"
)
_HREF_RE = re.compile(r'href="([^"]+)"', re.IGNORECASE)


class _EnvCtx:
    """Scoped environment variable override helper."""

    def __init__(self, updates: dict[str, Optional[str]]) -> None:
        self._updates = updates
        self._prev: dict[str, Optional[str]] = {}

    def __enter__(self) -> "_EnvCtx":
        for k, v in self._updates.items():
            self._prev[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *args: object) -> None:
        for k, prev in self._prev.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


def _base_test_env(extra: Optional[dict[str, Optional[str]]] = None) -> dict[str, Optional[str]]:
    env: dict[str, Optional[str]] = {
        "VACATION_PLANNER_AUTH_TEST_MODE": "1",
        "VACATION_PLANNER_ADMIN_EMAILS": ADMIN_EMAIL,
        "ELAL_LIVE_FETCH_ENABLED": "0",
        "SMTP_TEST_MODE": "1",
        "MAILING_TOKEN_SECRET": "test-newsletter-hmac-secret-2026",
    }
    if extra:
        env.update(extra)
    return env


def _login_user(
    client: VacationPlannerTestClient,
    email: str,
    *,
    display_name: Optional[str] = None,
) -> dict[str, Any]:
    resp = client.post(
        "/api/v1/auth/test-login",
        json={"email": email, "display_name": display_name or email.split("@", 1)[0]},
    )
    assert resp.status_code == 200, f"Login failed for {email}: {resp.status_code} {resp.text}"
    sess = client.get("/api/v1/auth/session")
    assert sess.status_code == 200, sess.text
    return sess.json()


def _signup_via_oauth_callback(
    client: VacationPlannerTestClient,
    email: str,
    *,
    display_name: Optional[str] = None,
) -> dict[str, Any]:
    """Drive the real `/api/v1/auth/google/login` -> `/api/v1/auth/google/callback` flow to trigger `_on_gmail_signin`."""
    captured_nonces: list[str] = []
    captured_verifiers: list[str] = []
    repo = client.router.repository
    orig_create = repo.create_oauth_login_state

    def _spy_create_state(*args: Any, **kwargs: Any) -> Any:
        nonce_val = kwargs.get("nonce") if "nonce" in kwargs else args[2]
        verifier_val = kwargs.get("code_verifier") if "code_verifier" in kwargs else args[1]
        captured_nonces.append(str(nonce_val))
        captured_verifiers.append(str(verifier_val))
        return orig_create(*args, **kwargs)

    def _exchanger(
        code: str,
        code_verifier: str,
        redirect_uri: str,
        client_id: str,
        client_secret: str,
    ) -> dict[str, Any]:
        assert code == "test-google-auth-code"
        assert code_verifier == captured_verifiers[-1]
        now_ep = int(time.time())
        id_tok = build_unsigned_or_hs256_jwt_for_test(
            {
                "iss": "https://accounts.google.com",
                "aud": client_id,
                "sub": f"google-sub-{sha256_hex(email.lower())[:24]}",
                "email": email,
                "email_verified": True,
                "name": display_name or email.split("@", 1)[0],
                "nonce": captured_nonces[-1],
                "iat": now_ep,
                "exp": now_ep + 3600,
            }
        )
        return {
            "id_token": id_tok,
            "access_token": "ephemeral-access-token",
            "refresh_token": "ephemeral-refresh-token",
        }

    client.router.auth_service.token_exchanger = _exchanger
    repo.create_oauth_login_state = _spy_create_state  # type: ignore[method-assign]
    try:
        with _EnvCtx(
            {
                "GOOGLE_OAUTH_CLIENT_ID": "unit-test-client-id.apps.googleusercontent.com",
                "GOOGLE_OAUTH_CLIENT_SECRET": "unit-test-client-secret",
                "VACATION_PLANNER_AUTH_TEST_MODE": None,
            }
        ):
            login_resp = client.get("/api/v1/auth/google/login")
            assert login_resp.status_code == 302, login_resp.text
            loc = login_resp.headers["Location"]
            q_map = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(loc).query))
            assert q_map["code_challenge"] == pkce_s256_challenge(captured_verifiers[-1])
            cb_resp = client.get(
                f"/api/v1/auth/google/callback?code=test-google-auth-code&state={urllib.parse.quote(q_map['state'])}"
            )
            assert cb_resp.status_code == 302, cb_resp.text
            sess = client.get("/api/v1/auth/session")
            assert sess.status_code == 200 and sess.json()["authenticated"] is True
            return sess.json()
    finally:
        repo.create_oauth_login_state = orig_create  # type: ignore[method-assign]


def _seed_live_bonus_pair(
    repo: SQLiteRepository,
    *,
    dest_iata: str,
    dep_date: date,
    ret_date: date,
    cabin: str = "ECONOMY",
    seats: int = 2,
    points: int = 12000,
    flight_prefix: str = "LY38",
    source_tag: str = "#live",
    dep_time: str = "09:00",
    ret_time: str = "16:00",
) -> None:
    """Insert a matching outbound + inbound `elal_bonus_availability` pair."""
    cabin_u = cabin.upper()
    econ_s = seats if cabin_u == "ECONOMY" else 0
    prem_s = seats if cabin_u == "PREMIUM" else 0
    bus_s = seats if cabin_u == "BUSINESS" else 0
    two_plus = 1 if seats >= 2 else 0
    expires = (datetime.now(UTC) + timedelta(days=30)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    src = f"https://www.elal.com/rbddataclients/{source_tag}"
    out_fn = f"{flight_prefix}1"
    in_fn = f"{flight_prefix}2"
    rows = [
        (
            f"{out_fn}_{dep_date.isoformat()}_{dest_iata}_{cabin_u}",
            "TLV",
            dest_iata,
            "OUTBOUND",
            out_fn,
            dep_date.isoformat(),
            dep_time,
            "12:30",
            econ_s,
            two_plus if econ_s else 0,
            prem_s,
            two_plus if prem_s else 0,
            bus_s,
            two_plus if bus_s else 0,
            points if econ_s else None,
            points if prem_s else None,
            points if bus_s else None,
            src,
            expires,
        ),
        (
            f"{in_fn}_{ret_date.isoformat()}_{dest_iata}_{cabin_u}",
            dest_iata,
            "TLV",
            "INBOUND",
            in_fn,
            ret_date.isoformat(),
            ret_time,
            "21:00",
            econ_s,
            two_plus if econ_s else 0,
            prem_s,
            two_plus if prem_s else 0,
            bus_s,
            two_plus if bus_s else 0,
            points if econ_s else None,
            points if prem_s else None,
            points if bus_s else None,
            src,
            expires,
        ),
    ]
    with repo.connection() as conn:
        conn.executemany(
            """
            INSERT OR REPLACE INTO elal_bonus_availability (
                id, origin_iata, destination_iata, direction, flight_number,
                flight_date, departure_time_local, arrival_time_local,
                economy_award_seats, economy_seats_is_two_plus,
                premium_award_seats, premium_seats_is_two_plus,
                business_award_seats, business_seats_is_two_plus,
                economy_points_per_pax, premium_points_per_pax, business_points_per_pax,
                source_url, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )


def _create_opted_in_user(
    db_path: Path,
    email: str,
    *,
    locale: str = "he",
    display_name: Optional[str] = None,
    opt_in: bool = True,
    topics: Optional[dict[str, bool]] = None,
    clear_onboarding: bool = True,
) -> dict[str, Any]:
    """Create a verified user via test-login and configure marketing preferences."""
    cli = VacationPlannerTestClient(db_path=db_path)
    sess = _login_user(cli, email, display_name=display_name)
    user_id = sess["user"]["id"]
    csrf = sess["csrf_token"]
    prefs: dict[str, Any] = {
        "preferred_locale": locale,
        "award_seat_alerts": True,
    }
    if opt_in:
        prefs["marketing_opt_in"] = True
    if topics is not None:
        prefs["marketing_topics"] = topics
    r = cli.put(
        "/api/v1/auth/notifications",
        json={"notifications_enabled": True, "notification_preferences": prefs},
        headers={"X-CSRF-Token": csrf},
    )
    assert r.status_code == 200, r.text
    if clear_onboarding:
        # Mark onboarding completed so broadcast tests aren't blocked by 7-day grace unless explicitly tested
        cli.router.repository.update_user_onboarding_state(
            user_id, {"exited_at": "2026-01-01T00:00:00Z", "exit_reason": "completed"}
        )
    return cli.router.repository.get_user_by_id(user_id)


def _extract_site_links(html_doc: str, base_url: str = BASE_URL) -> list[str]:
    """Extract all clickable site links (excluding mailto/unsubscribe/opt-in endpoints)."""
    out: list[str] = []
    for raw_href in _HREF_RE.findall(html_doc or ""):
        href = raw_href.replace("&amp;", "&")
        if not href.startswith(base_url):
            continue
        if "/api/v1/mailing/unsubscribe/" in href:
            continue
        out.append(href)
    return out


# ===========================================================================
# 1. Distance-Matched Ideal Vacation Bands & IdealVacationSelector
# ===========================================================================


class TestIdealVacationSelectorAndBands(unittest.TestCase):
    def test_resolve_ideal_nights_band_distance_rules(self) -> None:
        # Long-haul (>= 421 min): hard floor 8 nights, ideal 9..16, strictly excluded from weekend_escape
        for code in ("BKK", "NRT", "JFK", "NYC", "TYO"):
            band = resolve_ideal_nights_band(code, "general")
            self.assertIsNotNone(band, f"Expected band for {code}")
            self.assertEqual(band["haul"], "long", code)
            self.assertEqual(band["min_nights"], 8, code)
            self.assertGreaterEqual(band["ideal_min"], 9, code)
            self.assertFalse(band["weekend_allowed"], code)
            self.assertIsNone(
                resolve_ideal_nights_band(code, "weekend_escape"),
                f"{code} must be excluded from weekend_escape",
            )

        # Short-haul (<= 210 min): min 2, ideal 3..5, weekend 2..4
        for code in ("ATH", "LCA"):
            band = resolve_ideal_nights_band(code, "general")
            self.assertEqual(band["haul"], "short", code)
            self.assertEqual(band["min_nights"], 2, code)
            self.assertEqual((band["ideal_min"], band["ideal_max"]), (3, 5), code)
            wk = resolve_ideal_nights_band(code, "weekend_escape")
            self.assertIsNotNone(wk, code)
            self.assertTrue(wk["weekend_allowed"])
            self.assertEqual((wk["weekend_min"], wk["weekend_max"]), (2, 4), code)

        # Mid-haul (211..250 min): min 4, ideal 4..8, weekend 3..4
        for code in ("FCO", "VIE"):
            band = resolve_ideal_nights_band(code, "general")
            self.assertEqual(band["haul"], "mid", code)
            self.assertEqual(band["min_nights"], 4, code)
            self.assertEqual((band["ideal_min"], band["ideal_max"]), (4, 8), code)
            wk = resolve_ideal_nights_band(code, "weekend_escape")
            self.assertIsNotNone(wk, code)
            self.assertTrue(wk["weekend_allowed"])
            self.assertEqual((wk["weekend_min"], wk["weekend_max"]), (3, 4), code)

        # Western European city-breaks (251..355 min): mid-haul for general, allowed for weekend_escape with 3..4 nights min
        for code in ("CDG", "AMS", "BCN", "LHR", "MAD", "LIS", "OPO"):
            gen = resolve_ideal_nights_band(code, "general")
            self.assertEqual(gen["haul"], "mid", code)
            self.assertEqual(gen["min_nights"], 4, code)
            self.assertTrue(gen["weekend_allowed"], code)
            wk = resolve_ideal_nights_band(code, "weekend_escape")
            self.assertIsNotNone(wk, f"{code} must be allowed for European weekend_escape")
            self.assertEqual((wk["weekend_min"], wk["weekend_max"]), (3, 4), code)

        # Distant non-European / excluded routes (SEZ 380m, RAK 360m, DME 315m): strictly excluded from weekend_escape
        for code in ("SEZ", "RAK", "DME"):
            gen = resolve_ideal_nights_band(code, "general")
            self.assertIsNotNone(gen, code)
            self.assertFalse(gen["weekend_allowed"], code)
            self.assertIsNone(resolve_ideal_nights_band(code, "weekend_escape"), code)

    def test_selector_enforces_long_haul_floor_yom_kippur_and_workday_efficiency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = SQLiteRepository(db_path=Path(tmpdir) / "sel.db", auto_seed=False)
            try:
                selector = IdealVacationSelector(repo)
                as_of = date(2026, 8, 1)

                # 1. Long-haul BKK with ONLY short trips (3, 5, 7 nights) -> MUST return None (never < 8 nights!)
                for n in (3, 5, 7):
                    _seed_live_bonus_pair(
                        repo,
                        dest_iata="BKK",
                        dep_date=date(2026, 10, 1),
                        ret_date=date(2026, 10, 1) + timedelta(days=n),
                        points=30000,
                        flight_prefix=f"LY8{n}",
                    )
                self.assertIsNone(
                    selector.select_best_trip("BKK", as_of_date=as_of),
                    "BKK must NEVER recommend < 8 nights",
                )
                self.assertIsNone(
                    selector.select_best_trip("BKK", campaign_type="weekend_escape", as_of_date=as_of),
                    "BKK must NEVER be selected for weekend_escape",
                )

                # Adding a 11-night BKK pair -> selector picks the >= 8 night itinerary
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="BKK",
                    dep_date=date(2026, 10, 5),
                    ret_date=date(2026, 10, 16),
                    points=30000,
                    flight_prefix="LY08",
                )
                bkk_pick = selector.select_best_trip("BKK", as_of_date=as_of)
                self.assertIsNotNone(bkk_pick)
                self.assertGreaterEqual(bkk_pick["nights"], 8)
                self.assertEqual(bkk_pick["nights"], 11)

                # 2. Yom Kippur strict exclusion (2026-09-20 / 2026-09-21 blocked in TLV)
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="ATH",
                    dep_date=date(2026, 9, 20),  # Erev Yom Kippur -> blocked!
                    ret_date=date(2026, 9, 24),
                    points=9000,
                    flight_prefix="LY54",
                )
                self.assertIsNone(
                    selector.select_best_trip(
                        "ATH",
                        window_start=date(2026, 9, 19),
                        window_end=date(2026, 9, 26),
                        as_of_date=as_of,
                    ),
                    "Yom Kippur flight pair must be strictly excluded",
                )

                # 3. Workday efficiency ranking: Thu->Sun (3 nights, ~1 workday) beats Mon->Thu (3 nights, ~4 workdays)
                # 2026-11-02 is Monday; 2026-11-05 is Thursday; 2026-11-08 is Sunday
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="LCA",
                    dep_date=date(2026, 11, 2),
                    ret_date=date(2026, 11, 5),
                    points=8000,
                    flight_prefix="LY24",
                )
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="LCA",
                    dep_date=date(2026, 11, 5),
                    ret_date=date(2026, 11, 8),
                    points=8000,
                    flight_prefix="LY25",
                )
                lca_pick = selector.select_best_trip(
                    "LCA",
                    window_start=date(2026, 11, 1),
                    window_end=date(2026, 11, 10),
                    as_of_date=as_of,
                )
                self.assertIsNotNone(lca_pick)
                self.assertEqual(lca_pick["dep_date"], "2026-11-05")
                self.assertEqual(lca_pick["ret_date"], "2026-11-08")

                # 4. Mid-haul European weekend_escape allowed with 3-night floor (2-night LHR rejected; 3-night LHR & FCO accepted); SEZ excluded
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 8, 13),  # Thursday
                    ret_date=date(2026, 8, 16),  # Sunday (3 nights)
                    points=12000,
                    flight_prefix="LY38",
                )
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="LHR",
                    dep_date=date(2026, 8, 13),  # Thursday
                    ret_date=date(2026, 8, 15),  # Saturday (2 nights -> MUST be rejected for LHR!)
                    points=15000,
                    flight_prefix="LY30",
                )
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="SEZ",
                    dep_date=date(2026, 8, 13),
                    ret_date=date(2026, 8, 16),
                    points=20000,
                    flight_prefix="LY79",
                )
                fco_wk = selector.select_best_trip(
                    "FCO", campaign_type="weekend_escape", as_of_date=as_of
                )
                self.assertIsNotNone(fco_wk)
                self.assertEqual(fco_wk["nights"], 3)
                self.assertIsNone(
                    selector.select_best_trip("LHR", campaign_type="weekend_escape", as_of_date=as_of),
                    "2-night LHR weekend must be rejected (min 3 nights for 251..355m)",
                )
                self.assertIsNone(
                    selector.select_best_trip("SEZ", campaign_type="weekend_escape", as_of_date=as_of),
                    "SEZ must remain excluded from weekend_escape",
                )
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="LHR",
                    dep_date=date(2026, 8, 13),  # Thursday
                    ret_date=date(2026, 8, 16),  # Sunday (3 nights -> accepted!)
                    points=15000,
                    flight_prefix="LY31",
                )
                lhr_wk = selector.select_best_trip(
                    "LHR", campaign_type="weekend_escape", as_of_date=as_of
                )
                self.assertIsNotNone(lhr_wk)
                self.assertEqual(lhr_wk["nights"], 3)
            finally:
                repo.close()

    def test_tuesday_deal_per_period_per_cabin_clamping(self) -> None:
        """Spotlight must strictly clamp dates to deal period and only use cabins listed for that period."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "tue_clamp.db"
            with _EnvCtx(_base_test_env()):
                client = VacationPlannerTestClient(db_path=db_path)
                repo = client.router.repository
                as_of = date(2026, 11, 24)  # Tuesday

                # Deal lists FCO ONLY in BUSINESS during 2026-12-01..2026-12-10
                deal_override = {
                    "deal_date": "2026-11-24",
                    "discount_pct": 50,
                    "headline_he": "מבצע יום שלישי — 50% הנחה בנקודות",
                    "subtitle_he": "מחלקת עסקים לרומא",
                    "periods": [
                        {
                            "period_index": 0,
                            "label_he": "1–10 בדצמבר 2026",
                            "start_date": "2026-12-01",
                            "end_date": "2026-12-10",
                            "economy_destinations": [],
                            "premium_destinations": [],
                            "business_destinations": [
                                {
                                    "search_code": "ROM",
                                    "airport_iatas": ["FCO"],
                                    "city_he": "רומא",
                                    "city_en": "Rome",
                                }
                            ],
                            "destinations": [
                                {
                                    "search_code": "ROM",
                                    "airport_iatas": ["FCO"],
                                    "city_he": "רומא",
                                    "city_en": "Rome",
                                }
                            ],
                        }
                    ],
                }

                # Seed Economy in-period (DISALLOWED cabin for this period) and Business out-of-period (DISALLOWED dates)
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 3),
                    ret_date=date(2026, 12, 7),
                    cabin="ECONOMY",
                    points=12000,
                    flight_prefix="LY38",
                )
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 15),
                    ret_date=date(2026, 12, 20),
                    cabin="BUSINESS",
                    points=40000,
                    flight_prefix="LY39",
                )

                draft_none = client.router.newsletter_service.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=as_of,
                    deal_override=deal_override,
                )
                meta_none = json.loads(draft_none["campaign"]["metadata_json"])
                self.assertIsNone(
                    meta_none.get("spotlight"),
                    "Must NOT pick Economy when period only allows Business, nor out-of-period Business",
                )

                # Now seed an in-period BUSINESS pair -> MUST be chosen with 50% discounted points!
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 3),
                    ret_date=date(2026, 12, 8),
                    cabin="BUSINESS",
                    points=40000,
                    flight_prefix="LY37",
                )
                draft_ok = client.router.newsletter_service.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=as_of,
                    deal_override=deal_override,
                )
                spotlight = json.loads(draft_ok["campaign"]["metadata_json"]).get("spotlight")
                self.assertIsNotNone(spotlight)
                self.assertEqual(spotlight["cabin"], "BUSINESS")
                self.assertGreaterEqual(spotlight["dep_date"], "2026-12-01")
                self.assertLessEqual(spotlight["ret_date"], "2026-12-10")
                self.assertEqual(spotlight["discount_pct"], 50)
                # Uses official El Al Award Chart FLY CARD rate (matching live site) with 50% discount
                chart_q = client.router.award_chart_service.price_itinerary(
                    dest_iata="FCO",
                    return_origin_iata="FCO",
                    dep_date=date(2026, 12, 3),
                    ret_date=date(2026, 12, 8),
                    cabin="BUSINESS",
                    bonus_direction_coverage="BOTH_DIRECTIONS",
                    has_flycard=True,
                )
                expected_rt = int(chart_q["flycard_points"]) if chart_q else 80000
                self.assertEqual(spotlight["points_per_ticket"], expected_rt)
                self.assertEqual(spotlight["discounted_points_per_ticket"], expected_rt // 2)


# ===========================================================================
# 2. All 5 Broadcast Drafts, Rigid UTM Matrix, Brand/Design & XSS Safety
# ===========================================================================


class TestCampaignDraftsUtmBrandAndXss(unittest.TestCase):
    def test_all_5_broadcast_drafts_and_rigid_utm_matrix_and_brand_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "drafts.db"
            with _EnvCtx(_base_test_env()):
                admin_cli = VacationPlannerTestClient(db_path=db_path)
                sess = _login_user(admin_cli, ADMIN_EMAIL)
                csrf = sess["csrf_token"]
                repo = admin_cli.router.repository
                as_of = date(2026, 11, 24)  # Tuesday

                # Seed rich live availability across short/mid/long haul
                _seed_live_bonus_pair(repo, dest_iata="ATH", dep_date=date(2026, 12, 3), ret_date=date(2026, 12, 6), points=9000, flight_prefix="LY54")
                _seed_live_bonus_pair(repo, dest_iata="FCO", dep_date=date(2026, 12, 10), ret_date=date(2026, 12, 15), points=12000, flight_prefix="LY38")
                _seed_live_bonus_pair(repo, dest_iata="VIE", dep_date=date(2026, 12, 4), ret_date=date(2026, 12, 8), points=11000, flight_prefix="LY36")
                _seed_live_bonus_pair(repo, dest_iata="BKK", dep_date=date(2026, 12, 3), ret_date=date(2026, 12, 6), points=30000, flight_prefix="LY81")
                _seed_live_bonus_pair(repo, dest_iata="BKK", dep_date=date(2027, 1, 10), ret_date=date(2027, 1, 21), points=30000, flight_prefix="LY82")
                # Holiday window (Chanukah Dec 2026 / Purim / Pesach 2027)
                _seed_live_bonus_pair(repo, dest_iata="FCO", dep_date=date(2027, 4, 21), ret_date=date(2027, 4, 28), points=14000, flight_prefix="LY35")

                # Save a Tuesday deal so tuesday_deal draft uses real deal data
                dest_items = [
                    {"search_code": "ATH", "airport_iatas": ["ATH"], "city_he": "אתונה", "city_en": "Athens"},
                    {"search_code": "ROM", "airport_iatas": ["FCO"], "city_he": "רומא", "city_en": "Rome"},
                ]
                repo.upsert_elal_tuesday_deal(
                    {
                        "deal_date": "2026-11-24",
                        "discount_pct": 50,
                        "headline_he": "מבצע יום שלישי — 50% הנחה",
                        "subtitle_he": "טיסות בונוס נבחרות",
                        "periods": [
                            {
                                "period_index": 0,
                                "label_he": "דצמבר 2026",
                                "start_date": "2026-12-01",
                                "end_date": "2026-12-20",
                                "economy_destinations": dest_items,
                                "premium_destinations": [],
                                "business_destinations": [],
                                "destinations": dest_items,
                            }
                        ],
                    }
                )

                expected_mediums = {
                    "tuesday_deal": "email_tuesday",
                    "heatmap_hot_drop": "email_heatmap",
                    "holiday_radar": "email_holiday",
                    "weekend_escape": "email_weekend",
                    "opt_in_invite": "email_optin",
                }
                expected_non_trip_targets = {
                    "heatmap_hot_drop": ("open_heatmap", "view", "heatmap"),
                    "weekend_escape": ("browse_weekends", "holiday", "WEEKEND_GETAWAY"),
                }

                for camp_type, exp_medium in expected_mediums.items():
                    payload_req: dict[str, Any] = {
                        "campaign_type": camp_type,
                        "as_of": as_of.isoformat(),
                    }
                    if camp_type == "heatmap_hot_drop":
                        payload_req["override_dest"] = "FCO"
                    r = admin_cli.post(
                        "/api/v1/admin/mailing/draft",
                        json=payload_req,
                        headers={"X-CSRF-Token": csrf},
                    )
                    self.assertEqual(r.status_code, 200, f"{camp_type}: {r.text}")
                    data = r.json()
                    camp = data["campaign"]
                    self.assertEqual(camp["status"], "DRAFT")
                    self.assertEqual(camp["utm_medium"], exp_medium)
                    self.assertTrue(camp["utm_campaign"])

                    for loc, html_key, dir_val in (
                        ("he", "html_snapshot_he", 'dir="rtl"'),
                        ("en", "html_snapshot_en", 'dir="ltr"'),
                    ):
                        html_doc = camp[html_key]
                        self.assertIn(dir_val, html_doc, f"{camp_type}/{loc} missing {dir_val}")
                        self.assertIn(f'lang="{loc}"', html_doc)
                        # Brand & design invariants
                        self.assertIsNone(
                            _FORBIDDEN_HEX_RE.search(html_doc),
                            f"Forbidden color/token found in {camp_type}/{loc}",
                        )
                        self.assertIn("bonus", html_doc)
                        self.assertIn("#FFD166", html_doc)
                        self.assertNotIn("חינם לנצח", html_doc)
                        self.assertNotIn("free forever", html_doc.lower())
                        self.assertNotIn("לזוגות, ליחידים ולמשפחות", html_doc)
                        if loc == "he":
                            self.assertIn("עצמאי", html_doc)
                        else:
                            self.assertIn("independent", html_doc.lower())

                        # Rigid UTM assertions on every site link
                        links = _extract_site_links(html_doc)
                        self.assertGreater(len(links), 0, f"No site links in {camp_type}/{loc}")
                        seen_contents: dict[str, dict[str, str]] = {}
                        for link in links:
                            qs = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).query))
                            self.assertEqual(qs.get("utm_source"), "email", f"Bad utm_source in {link}")
                            self.assertEqual(qs.get("utm_medium"), exp_medium, f"Bad utm_medium in {link}")
                            self.assertTrue(qs.get("utm_campaign"), f"Missing utm_campaign in {link}")
                            self.assertTrue(qs.get("utm_content"), f"Missing utm_content in {link}")
                            seen_contents[qs["utm_content"]] = qs
                            if "dest" in qs:
                                self.assertTrue(qs.get("dep"), f"Trip link missing dep: {link}")
                                self.assertTrue(qs.get("ret"), f"Trip link missing ret: {link}")
                                self.assertIn(qs.get("cabin"), ("ECONOMY", "PREMIUM", "BUSINESS"))

                        if camp_type in expected_non_trip_targets:
                            c_key, p_name, p_val = expected_non_trip_targets[camp_type]
                            self.assertIn(c_key, seen_contents, f"Missing {c_key} in {camp_type}/{loc}")
                            self.assertEqual(seen_contents[c_key].get(p_name), p_val)

                    if camp_type in ("tuesday_deal", "heatmap_hot_drop", "weekend_escape"):
                        self.assertIn("#DAC9A7", camp["html_snapshot_he"])
                        self.assertIn("#0B6EB5", camp["html_snapshot_he"])

                    if camp_type == "weekend_escape":
                        meta = json.loads(camp["metadata_json"])
                        picks = meta.get("picks") or []
                        self.assertGreater(len(picks), 0)
                        for p in picks:
                            self.assertNotIn(p["dest_iata"], ("BKK", "NRT", "JFK", "SEZ", "RAK", "DME"))
                            self.assertLessEqual(p["duration_minutes"], 355)

    def test_onboarding_utm_targets_and_xss_escaping(self) -> None:
        hostile_subject = 'Deal <script>alert("xss")</script> & 50%'
        hostile_intro = 'שלום <img src=x onerror="alert(1)">\nשורה שנייה "quoted"'
        hostile_name = '<svg onload="alert(2)">יניב'

        step_targets = {
            "onboarding_step_1": ("onboarding_day0", "cta_first_search", None, None),
            "onboarding_step_2": ("onboarding_day3_hunter", "cta_create_alert", "view", "hunter"),
            "onboarding_step_3": ("onboarding_day7_bridges", "cta_bridges", "holiday", "BEST_YEAR_MAXIMIZER"),
        }
        for step_type, (exp_camp, exp_content, param_k, param_v) in step_targets.items():
            for loc in ("he", "en"):
                plain, html_doc = render_campaign_email(
                    campaign_type=step_type,
                    locale=loc,
                    subject=hostile_subject,
                    preview_text="preview <script>x</script>",
                    intro=hostile_intro,
                    payload={"utm_campaign": exp_camp},
                    base_url=BASE_URL,
                    unsubscribe_url=f"{BASE_URL}/api/v1/mailing/unsubscribe/tok123",
                    recipient_first_name=hostile_name,
                )
                self.assertIn("bonusflights", plain.lower())
                # Strict XSS escaping (hostile <img>/<svg>/<script> escaped; only static brand emblem + wordmark imgs allowed)
                self.assertNotIn("<script>", html_doc.lower())
                self.assertNotIn("<img src=x", html_doc.lower())
                self.assertEqual(html_doc.lower().count("<img "), 2)
                self.assertIn("&lt;img src=x", html_doc)
                self.assertNotIn("<svg ", html_doc.lower())
                self.assertNotIn('onerror="alert', html_doc.lower())
                self.assertNotIn('onload="alert', html_doc.lower())
                self.assertIn("&lt;script&gt;", html_doc)
                self.assertIn("<br", html_doc)

                # Brand & UTM checks
                self.assertIsNone(_FORBIDDEN_HEX_RE.search(html_doc))
                self.assertNotIn("חינם לנצח", html_doc)
                self.assertNotIn("לזוגות, ליחידים ולמשפחות", html_doc)
                links = _extract_site_links(html_doc)
                matched = False
                for link in links:
                    qs = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(link).query))
                    self.assertEqual(qs.get("utm_source"), "email")
                    self.assertEqual(qs.get("utm_medium"), "email_onboarding")
                    self.assertEqual(qs.get("utm_campaign"), exp_camp)
                    if qs.get("utm_content") == exp_content:
                        matched = True
                        if param_k:
                            self.assertEqual(qs.get(param_k), param_v)
                self.assertTrue(matched, f"Expected CTA {exp_content} in {step_type}/{loc}")


# ===========================================================================
# 3. Onboarding Drip Lifecycle, Quiet Hours, Day-3 Skip & 7-Day Grace
# ===========================================================================


class TestOnboardingDripAndGrace(unittest.TestCase):
    def test_signup_auto_enroll_zero_sync_smtp_quiet_hours_day3_skip_and_grace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "onboarding.db"
            with _EnvCtx(_base_test_env()):
                cli_a = VacationPlannerTestClient(db_path=db_path)
                sess_a = _signup_via_oauth_callback(cli_a, "newuser.a@gmail.com", display_name="Noa")
                uid_a = sess_a["user"]["id"]

                # Day-0 enroll happened in DB, ZERO synchronous SMTP emails sent during login!
                self.assertEqual(len(cli_a.router.share_email_service.get_test_outbox()), 0)
                st_a = cli_a.router.repository.get_user_onboarding_state(uid_a)
                self.assertIsNotNone(st_a)
                self.assertIsNone(st_a["step_1_sent_at"])

                # Create User B via real OAuth callback who will have an active saved_alert before Day 3
                cli_b = VacationPlannerTestClient(db_path=db_path)
                sess_b = _signup_via_oauth_callback(cli_b, "newuser.b@gmail.com", display_name="Dan")
                uid_b = sess_b["user"]["id"]
                with cli_a.router.repository.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, alert_name, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, window_start_date, window_end_date, unsubscribe_token_sha256, status
                        ) VALUES (?, ?, 'Rome Hunt', '["ROM"]', '["FCO"]', 'SPECIFIC_DATES', '2026-12-01', '2026-12-15', ?, 'ACTIVE')
                        """,
                        ("al-b-1", uid_b, "f" * 64),
                    )

                ns = cli_a.router.newsletter_service
                # Quiet hours in Israel (22:30 Asia/Jerusalem = 20:30Z in winter) -> 0 emails sent!
                quiet_dt = datetime(2026, 11, 24, 20, 30, tzinfo=UTC)
                res_quiet = ns.evaluate_and_send_onboarding_drip(
                    base_url=BASE_URL, now_dt=quiet_dt, ignore_quiet_hours=False
                )
                self.assertEqual(res_quiet["sent"], 0)
                self.assertEqual(len(cli_a.router.share_email_service.get_test_outbox()), 0)

                # Daytime in Israel (10:30 Asia/Jerusalem = 08:30Z in winter) -> Step 1 sent to A & B
                day0_dt = datetime(2026, 11, 24, 8, 30, tzinfo=UTC)
                cli_a.router.repository.update_user_onboarding_state(
                    uid_a, {"enrolled_at": "2026-11-24T08:00:00Z"}
                )
                cli_a.router.repository.update_user_onboarding_state(
                    uid_b, {"enrolled_at": "2026-11-24T08:00:00Z"}
                )
                res_d0 = ns.evaluate_and_send_onboarding_drip(
                    base_url=BASE_URL, now_dt=day0_dt, ignore_quiet_hours=False
                )
                self.assertEqual(res_d0["sent"], 2)
                # Re-running same step -> 0 duplicates
                res_d0_again = ns.evaluate_and_send_onboarding_drip(
                    base_url=BASE_URL, now_dt=day0_dt + timedelta(hours=1), ignore_quiet_hours=False
                )
                self.assertEqual(res_d0_again["sent"], 0)

                # 7-day onboarding grace: opt-in User A and dispatch heatmap_hot_drop (skipped!) vs tuesday_deal (sent!)
                cli_a.put(
                    "/api/v1/auth/notifications",
                    json={"notification_preferences": {"marketing_opt_in": True}},
                    headers={"X-CSRF-Token": sess_a["csrf_token"]},
                )
                _seed_live_bonus_pair(
                    cli_a.router.repository,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 10),
                    ret_date=date(2026, 12, 15),
                )
                hot_draft = ns.create_or_refresh_draft(
                    campaign_type="heatmap_hot_drop",
                    base_url=BASE_URL,
                    override_dest="FCO",
                    as_of_date=date(2026, 11, 24),
                )
                hot_res = ns.dispatch_campaign(
                    hot_draft["campaign"]["id"],
                    base_url=BASE_URL,
                    async_dispatch=False,
                    now_dt=day0_dt + timedelta(hours=2),
                )
                deliveries_hot = cli_a.router.repository.list_campaign_deliveries(hot_draft["campaign"]["id"])
                status_by_uid = {d["user_id"]: d["delivery_status"] for d in deliveries_hot}
                self.assertEqual(status_by_uid.get(uid_a), "SKIPPED_ONBOARDING_GRACE")
                self.assertEqual(hot_res["campaign"]["sent_count"], 0)

                # Tuesday deal is exempt from 7-day onboarding grace!
                tue_draft = ns.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=date(2026, 11, 24),
                )
                tue_res = ns.dispatch_campaign(
                    tue_draft["campaign"]["id"],
                    base_url=BASE_URL,
                    async_dispatch=False,
                    now_dt=day0_dt + timedelta(hours=3),
                )
                self.assertEqual(tue_res["campaign"]["sent_count"], 1)

                # Day 3 (+73h): User A (0 alerts) receives Step 2; User B (has active alert) is skipped!
                day3_dt = datetime(2026, 11, 27, 9, 30, tzinfo=UTC)
                res_d3 = ns.evaluate_and_send_onboarding_drip(
                    base_url=BASE_URL, now_dt=day3_dt, ignore_quiet_hours=False
                )
                self.assertEqual(res_d3["sent"], 1)
                st_a_d3 = cli_a.router.repository.get_user_onboarding_state(uid_a)
                st_b_d3 = cli_a.router.repository.get_user_onboarding_state(uid_b)
                self.assertIsNotNone(st_a_d3["step_2_sent_at"])
                self.assertIsNone(st_b_d3["step_2_sent_at"])
                self.assertEqual(st_b_d3["step_2_skipped_reason"], "has_active_alert")

                # Day 7 (+169h): both A & B receive Step 3 (bridges) and exit with exit_reason='completed'
                day7_dt = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
                res_d7 = ns.evaluate_and_send_onboarding_drip(
                    base_url=BASE_URL, now_dt=day7_dt, ignore_quiet_hours=False
                )
                self.assertEqual(res_d7["sent"], 2)
                for uid in (uid_a, uid_b):
                    st_final = cli_a.router.repository.get_user_onboarding_state(uid)
                    self.assertIsNotNone(st_final["step_3_sent_at"])
                    self.assertIsNotNone(st_final["exited_at"])
                    self.assertEqual(st_final["exit_reason"], "completed")


# ===========================================================================
# 4. Opt-In & RFC 8058 Unsubscribe Isolation (GET Read-Only + Real HTTP POST)
# ===========================================================================


class TestOptInAndRfc8058UnsubscribeIsolation(unittest.TestCase):
    def test_get_read_only_security_headers_rfc8058_http_text_plain_and_hunter_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "unsub.db"
            with _EnvCtx(_base_test_env()):
                cli = VacationPlannerTestClient(db_path=db_path)
                sess = _signup_via_oauth_callback(cli, "traveler.iso@gmail.com", display_name="Dana")
                uid = sess["user"]["id"]
                csrf = sess["csrf_token"]

                # Enable Bonus Hunter alerts AND create an ACTIVE saved_alert
                r_notif = cli.put(
                    "/api/v1/auth/notifications",
                    json={
                        "notifications_enabled": True,
                        "notification_preferences": {"award_seat_alerts": True},
                    },
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(r_notif.status_code, 200)
                with cli.router.repository.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, alert_name, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, window_start_date, window_end_date, unsubscribe_token_sha256, status
                        ) VALUES (?, ?, 'Athens Hunter', '["ATH"]', '["ATH"]', 'SPECIFIC_DATES', '2026-12-01', '2026-12-10', ?, 'ACTIVE')
                        """,
                        ("al-iso-1", uid, "a" * 64),
                    )

                ns = cli.router.newsletter_service
                optin_tok = ns.generate_signed_token("optin", uid)
                unsub_tok = ns.generate_signed_token("unsub", uid)

                # 1. GET /opt-in/<token> performs ZERO DB writes + strict security headers
                r_opt_get = cli.get(f"/api/v1/mailing/opt-in/{optin_tok}")
                self.assertEqual(r_opt_get.status_code, 200)
                hdrs_l = {k.lower(): v for k, v in r_opt_get.headers.items()}
                self.assertEqual(hdrs_l.get("referrer-policy"), "no-referrer")
                self.assertEqual(hdrs_l.get("x-robots-tag"), "noindex, nofollow")
                self.assertIn("no-store", hdrs_l.get("cache-control", ""))
                u_after_get = cli.router.repository.get_user_by_id(uid)
                self.assertEqual(u_after_get["notification_preferences"]["marketing_status"], "UNSET")
                self.assertFalse(u_after_get["notification_preferences"]["marketing_opt_in"])

                # 2. POST /opt-in/<token> flips UNSET -> OPTED_IN & marketing_opt_in=True
                r_opt_post = cli.post(
                    f"/api/v1/mailing/opt-in/{optin_tok}",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(r_opt_post.status_code, 200)
                u_opted = cli.router.repository.get_user_by_id(uid)
                self.assertEqual(u_opted["notification_preferences"]["marketing_status"], "OPTED_IN")
                self.assertTrue(u_opted["notification_preferences"]["marketing_opt_in"])
                self.assertTrue(u_opted["notifications_enabled"])

                # 3. GET /unsubscribe/<token> performs ZERO DB writes + strict security headers
                r_unsub_get = cli.get(f"/api/v1/mailing/unsubscribe/{unsub_tok}")
                self.assertEqual(r_unsub_get.status_code, 200)
                uhdrs = {k.lower(): v for k, v in r_unsub_get.headers.items()}
                self.assertEqual(uhdrs.get("referrer-policy"), "no-referrer")
                self.assertEqual(uhdrs.get("x-robots-tag"), "noindex, nofollow")
                self.assertIn("no-store", uhdrs.get("cache-control", ""))
                self.assertTrue(
                    cli.router.repository.get_user_by_id(uid)["notification_preferences"]["marketing_opt_in"]
                )

                # 4. Wrong-purpose & tampered tokens strictly return 404
                self.assertEqual(cli.get(f"/api/v1/mailing/unsubscribe/{optin_tok}").status_code, 404)
                self.assertEqual(cli.post(f"/api/v1/mailing/unsubscribe/{optin_tok}").status_code, 404)
                self.assertEqual(cli.get(f"/api/v1/mailing/opt-in/{unsub_tok}").status_code, 404)
                self.assertEqual(cli.post(f"/api/v1/mailing/opt-in/{unsub_tok}").status_code, 404)
                self.assertEqual(cli.get(f"/api/v1/mailing/unsubscribe/{unsub_tok}tampered").status_code, 404)
                self.assertEqual(cli.post("/api/v1/mailing/opt-in/not-a-valid-token").status_code, 404)

                # 5. Real HTTP POST with Content-Type: text/plain (RFC 8058 List-Unsubscribe=One-Click)
                srv = create_http_server(host="127.0.0.1", port=0, db_path=db_path)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/v1/mailing/unsubscribe/{unsub_tok}",
                        data=b"List-Unsubscribe=One-Click",
                        method="POST",
                        headers={"Content-Type": "text/plain; charset=utf-8"},
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")
                        self.assertEqual(resp.headers.get("X-Robots-Tag"), "noindex, nofollow")
                        self.assertIn("no-store", resp.headers.get("Cache-Control", ""))
                finally:
                    srv.shutdown()
                    srv.server_close()

                # Verify marketing + onboarding disabled, while Bonus Hunter is 100% UNTOUCHED!
                u_after = cli.router.repository.get_user_by_id(uid)
                self.assertFalse(u_after["notification_preferences"]["marketing_opt_in"])
                self.assertEqual(u_after["notification_preferences"]["marketing_status"], "OPTED_OUT")
                self.assertTrue(u_after["notification_preferences"]["onboarding_opt_out"])
                self.assertTrue(u_after["notifications_enabled"])
                self.assertTrue(u_after["notification_preferences"]["award_seat_alerts"])
                onb = cli.router.repository.get_user_onboarding_state(uid)
                self.assertIsNotNone(onb["exited_at"])
                with cli.router.repository.connection() as conn:
                    al_status = conn.execute(
                        "SELECT status FROM saved_alerts WHERE id = 'al-iso-1'"
                    ).fetchone()["status"]
                    self.assertEqual(al_status, "ACTIVE")

                # 6. Also verify form POST (`application/x-www-form-urlencoded`) re-opt-in & unsubscribe
                r_reopt = cli.post(f"/api/v1/mailing/opt-in/{optin_tok}", json={})
                self.assertEqual(r_reopt.status_code, 200)
                self.assertTrue(cli.router.repository.get_user_by_id(uid)["notification_preferences"]["marketing_opt_in"])

                srv2 = create_http_server(host="127.0.0.1", port=0, db_path=db_path)
                port2 = srv2.server_address[1]
                t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
                t2.start()
                try:
                    req_form = urllib.request.Request(
                        f"http://127.0.0.1:{port2}/api/v1/mailing/unsubscribe/{unsub_tok}",
                        data=b"action=unsubscribe_all",
                        method="POST",
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    with urllib.request.urlopen(req_form, timeout=5) as resp2:
                        self.assertEqual(resp2.status, 200)
                finally:
                    srv2.shutdown()
                    srv2.server_close()

                u_form = cli.router.repository.get_user_by_id(uid)
                self.assertEqual(u_form["notification_preferences"]["marketing_status"], "OPTED_OUT")
                self.assertTrue(u_form["notifications_enabled"])
                self.assertTrue(u_form["notification_preferences"]["award_seat_alerts"])


# ===========================================================================
# 5. Quota, Idempotency, PARTIAL Resume, Anti-Fatigue & Test-Email Isolation
# ===========================================================================


class TestQuotaIdempotencyAntiFatigueAndTestSend(unittest.TestCase):
    def test_test_send_isolation_cas_conflict_partial_resume_and_weekly_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dispatch.db"
            with _EnvCtx(_base_test_env()):
                admin_cli = VacationPlannerTestClient(db_path=db_path)
                sess_adm = _login_user(admin_cli, ADMIN_EMAIL)
                csrf = sess_adm["csrf_token"]
                # Mark admin opted-out so only our 3 test subscribers are targeted
                admin_cli.router.repository.update_user_notifications(
                    sess_adm["user"]["id"],
                    preferences={"marketing_opt_in": False},
                )

                u1 = _create_opted_in_user(db_path, "sub1@gmail.com", locale="he")
                u2 = _create_opted_in_user(db_path, "sub2@gmail.com", locale="en")
                u3 = _create_opted_in_user(db_path, "sub3@gmail.com", locale="he")

                # Configure daily_cap=4, alerts_reserve=2 -> available_for_campaigns = 2
                r_set = admin_cli.put(
                    "/api/v1/admin/settings",
                    json={"mailing_daily_cap": 4, "mailing_alerts_reserve": 2, "mailing_weekly_user_cap": 2},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(r_set.status_code, 200, r_set.text)

                draft_r = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "tuesday_deal", "as_of": "2026-11-24"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(draft_r.status_code, 200, draft_r.text)
                camp_id = draft_r.json()["campaign"]["id"]

                # 1. Test email send delivers ONLY to admin, leaves DRAFT status & 0 email_deliveries rows
                admin_cli.router.share_email_service.clear_test_outbox()
                test_r = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{camp_id}/test",
                    json={"locale": "he"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(test_r.status_code, 200, test_r.text)
                outbox = admin_cli.router.share_email_service.get_test_outbox()
                self.assertEqual(len(outbox), 1)
                self.assertEqual(outbox[0]["recipients"], [ADMIN_EMAIL])
                self.assertIn("[TEST]", outbox[0]["subject"])
                self.assertEqual(admin_cli.router.repository.get_email_campaign(camp_id)["status"], "DRAFT")
                self.assertEqual(len(admin_cli.router.repository.list_campaign_deliveries(camp_id)), 0)

                # 2. First dispatch hits quota after 2 of 3 subscribers -> PARTIAL (2 sent, 1 SKIPPED_QUOTA + admin SKIPPED_OPT_OUT)
                admin_cli.router.share_email_service.clear_test_outbox()
                send_r1 = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{camp_id}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(send_r1.status_code, 200, send_r1.text)
                c1 = send_r1.json()["campaign"]
                self.assertEqual(c1["status"], "PARTIAL")
                self.assertEqual(c1["sent_count"], 2)
                self.assertEqual(len(admin_cli.router.share_email_service.get_test_outbox()), 2)
                deliv1 = admin_cli.router.repository.list_campaign_deliveries(camp_id)
                sub_ids = {u1["id"], u2["id"], u3["id"]}
                sub_deliv1 = [d for d in deliv1 if d["user_id"] in sub_ids]
                self.assertEqual(
                    sorted(d["delivery_status"] for d in sub_deliv1),
                    ["SKIPPED_QUOTA", "TEST_OUTBOX", "TEST_OUTBOX"],
                )

                # 3. Raise daily_cap so remaining quota allows 1 more -> PARTIAL resume retries ONLY the SKIPPED_QUOTA user!
                admin_cli.put(
                    "/api/v1/admin/settings",
                    json={"mailing_daily_cap": 10, "mailing_alerts_reserve": 2},
                    headers={"X-CSRF-Token": csrf},
                )
                admin_cli.router.share_email_service.clear_test_outbox()
                send_r2 = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{camp_id}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(send_r2.status_code, 200, send_r2.text)
                c2 = send_r2.json()["campaign"]
                self.assertEqual(c2["status"], "SENT")
                self.assertEqual(c2["sent_count"], 3)  # Exact recomputed count, zero double counting
                sub_deliv2 = [
                    d for d in admin_cli.router.repository.list_campaign_deliveries(camp_id)
                    if d["user_id"] in sub_ids
                ]
                self.assertEqual(sorted(d["delivery_status"] for d in sub_deliv2), ["TEST_OUTBOX"] * 3)
                self.assertEqual(len(admin_cli.router.share_email_service.get_test_outbox()), 1)

                # 4. Re-sending a SENT campaign returns 409 CAS conflict & delivers 0 duplicates
                admin_cli.router.share_email_service.clear_test_outbox()
                send_dup = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{camp_id}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(send_dup.status_code, 409)
                self.assertEqual(len(admin_cli.router.share_email_service.get_test_outbox()), 0)

                # 5. Weekly frequency cap (2): 2nd campaign succeeds, 3rd campaign in 7 days skips all 3 with SKIPPED_FREQ_CAP
                for idx, ctype in enumerate(("heatmap_hot_drop", "holiday_radar"), start=2):
                    dr = admin_cli.post(
                        "/api/v1/admin/mailing/draft",
                        json={"campaign_type": ctype, "as_of": "2026-11-24"},
                        headers={"X-CSRF-Token": csrf},
                    )
                    cid = dr.json()["campaign"]["id"]
                    sr = admin_cli.post(
                        f"/api/v1/admin/mailing/campaigns/{cid}/send",
                        json={"confirm": True, "sync": True},
                        headers={"X-CSRF-Token": csrf},
                    )
                    self.assertEqual(sr.status_code, 200, sr.text)
                    if idx == 2:
                        self.assertEqual(sr.json()["campaign"]["sent_count"], 3)
                    else:
                        self.assertEqual(sr.json()["campaign"]["sent_count"], 0)
                        d3 = [
                            d for d in admin_cli.router.repository.list_campaign_deliveries(cid)
                            if d["user_id"] in sub_ids
                        ]
                        self.assertEqual(len(d3), 3)
                        self.assertTrue(all(d["delivery_status"] == "SKIPPED_FREQ_CAP" for d in d3))

                # Also verify unused user references
                self.assertEqual(len({u1["id"], u2["id"], u3["id"]}), 3)

    def test_locked_daily_resend_quota_formula_both_regimes_and_onboarding_stop(self) -> None:
        """Verify `max(0, max(0, daily_cap - max(alerts_reserve, alerts_sent_today)) - campaigns_sent_today)`."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "quota_formula.db"
            with _EnvCtx(_base_test_env()):
                cli = VacationPlannerTestClient(db_path=db_path)
                sess = _login_user(cli, ADMIN_EMAIL)
                uid_adm = sess["user"]["id"]
                repo = cli.router.repository
                ns = cli.router.newsletter_service
                today_dt = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
                today_iso = today_dt.isoformat().replace("+00:00", "Z")

                # Set daily_cap=10, alerts_reserve=4
                repo.set_admin_settings({"mailing_daily_cap": 10, "mailing_alerts_reserve": 4})

                # Seed a dummy saved_alert so alert_deliveries FK is satisfied
                with repo.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO saved_alerts (
                            id, user_id, alert_name, destination_iatas_json, expanded_airport_iatas_json,
                            date_selection_mode, window_start_date, window_end_date, unsubscribe_token_sha256
                        ) VALUES ('al-q-1', ?, 'Quota Alert', '["FCO"]', '["FCO"]', 'SPECIFIC_DATES', '2026-12-01', '2026-12-10', ?)
                        """,
                        (uid_adm, "d" * 64),
                    )
                    # Regime A: alerts_sent_today (2) < alerts_reserve (4) -> reserve dominates -> budget=6
                    for i in range(2):
                        conn.execute(
                            """
                            INSERT INTO alert_deliveries (
                                id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at
                            ) VALUES (?, 'al-q-1', ?, ?, '[]', 'SENT', ?)
                            """,
                            (f"ad-a-{i}", uid_adm, f"fp-{i}", today_iso),
                        )

                q_a = ns.compute_daily_quota_summary(now_dt=today_dt)
                self.assertEqual(q_a["alerts_sent_today"], 2)
                self.assertEqual(q_a["effective_alerts_reserved"], 4)
                self.assertEqual(q_a["campaign_budget_today"], 6)
                self.assertEqual(q_a["available_for_campaigns"], 6)

                # Regime B: alerts_sent_today (8) > alerts_reserve (4) -> actual alerts dominate -> budget=2
                with repo.connection() as conn:
                    for i in range(2, 8):
                        conn.execute(
                            """
                            INSERT INTO alert_deliveries (
                                id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at
                            ) VALUES (?, 'al-q-1', ?, ?, '[]', 'SENT', ?)
                            """,
                            (f"ad-b-{i}", uid_adm, f"fp-{i}", today_iso),
                        )

                q_b = ns.compute_daily_quota_summary(now_dt=today_dt)
                self.assertEqual(q_b["alerts_sent_today"], 8)
                self.assertEqual(q_b["effective_alerts_reserved"], 8)
                self.assertEqual(q_b["campaign_budget_today"], 2)
                self.assertEqual(q_b["available_for_campaigns"], 2)

                # Add 2 more alerts -> alerts_sent_today (10) == daily_cap (10) -> available_for_campaigns == 0
                with repo.connection() as conn:
                    for i in range(8, 10):
                        conn.execute(
                            """
                            INSERT INTO alert_deliveries (
                                id, alert_id, user_id, match_fingerprint, matched_flights_json, delivery_status, sent_at
                            ) VALUES (?, 'al-q-1', ?, ?, '[]', 'SENT', ?)
                            """,
                            (f"ad-c-{i}", uid_adm, f"fp-{i}", today_iso),
                        )

                q_zero = ns.compute_daily_quota_summary(now_dt=today_dt)
                self.assertEqual(q_zero["available_for_campaigns"], 0)

                # Onboarding drip MUST stop at 0 when available_for_campaigns == 0
                cli.router.share_email_service.clear_test_outbox()
                onb_res = ns.evaluate_and_send_onboarding_drip(
                    base_url=BASE_URL, now_dt=today_dt, ignore_quiet_hours=True
                )
                self.assertEqual(onb_res["sent"], 0)
                self.assertEqual(len(cli.router.share_email_service.get_test_outbox()), 0)

    def test_cross_campaign_one_time_opt_in_invite_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "optin_dedupe.db"
            with _EnvCtx(_base_test_env()):
                admin_cli = VacationPlannerTestClient(db_path=db_path)
                sess_adm = _login_user(admin_cli, ADMIN_EMAIL)
                csrf = sess_adm["csrf_token"]
                # Mark admin OPTED_IN so admin isn't in UNSET invite pool
                admin_cli.router.repository.update_user_notifications(
                    sess_adm["user"]["id"], preferences={"marketing_opt_in": True}
                )

                # Create UNSET user 1
                u1 = _create_opted_in_user(db_path, "unset1@gmail.com", opt_in=False)

                # First opt_in_invite campaign targets u1 and sends 1 email
                d1 = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "opt_in_invite", "as_of": "2026-11-24"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(d1.status_code, 200)
                self.assertEqual(d1.json()["campaign"]["estimated_recipients"], 1)
                cid1 = d1.json()["campaign"]["id"]

                s1 = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{cid1}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(s1.status_code, 200)
                self.assertEqual(s1.json()["campaign"]["sent_count"], 1)

                # Add UNSET user 2; u1 is STILL UNSET, yet must be excluded from 2nd opt_in_invite draft & send!
                u2 = _create_opted_in_user(db_path, "unset2@gmail.com", opt_in=False)
                d2 = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "opt_in_invite", "as_of": "2026-11-25"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(d2.status_code, 200)
                self.assertEqual(d2.json()["campaign"]["estimated_recipients"], 1)
                cid2 = d2.json()["campaign"]["id"]

                admin_cli.router.share_email_service.clear_test_outbox()
                s2 = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{cid2}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(s2.status_code, 200)
                self.assertEqual(s2.json()["campaign"]["sent_count"], 1)
                outbox2 = admin_cli.router.share_email_service.get_test_outbox()
                self.assertEqual(len(outbox2), 1)
                self.assertEqual(outbox2[0]["recipients"], ["unset2@gmail.com"])
                self.assertNotEqual(u1["id"], u2["id"])


# ===========================================================================
# 6. Admin Settings Auth/CSRF/Validation & Analytics + Heatmap Exclusion
# ===========================================================================


class TestAdminSettingsAndExclusionIntegration(unittest.TestCase):
    def test_auth_csrf_validation_bounds_and_analytics_plus_heatmap_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "admin_settings.db"
            with _EnvCtx(_base_test_env()):
                guest = VacationPlannerTestClient(db_path=db_path)
                # 1. Auth enforcement: 401 guest
                self.assertEqual(guest.get("/api/v1/admin/settings").status_code, 401)
                self.assertEqual(guest.put("/api/v1/admin/settings", json={}).status_code, 401)
                self.assertEqual(guest.get("/api/v1/admin/mailing/overview").status_code, 401)
                self.assertEqual(
                    guest.post("/api/v1/admin/mailing/draft", json={"campaign_type": "tuesday_deal"}).status_code,
                    401,
                )

                # 2. Auth enforcement: 403 non-admin
                non_admin = VacationPlannerTestClient(db_path=db_path)
                na_sess = _login_user(non_admin, "regular.user@gmail.com")
                self.assertEqual(non_admin.get("/api/v1/admin/settings").status_code, 403)
                self.assertEqual(
                    non_admin.put(
                        "/api/v1/admin/settings",
                        json={"mailing_daily_cap": 50},
                        headers={"X-CSRF-Token": na_sess["csrf_token"]},
                    ).status_code,
                    403,
                )
                self.assertEqual(non_admin.get("/api/v1/admin/mailing/overview").status_code, 403)

                # 3. Admin missing CSRF -> 403 on PUT/POST
                admin = VacationPlannerTestClient(db_path=db_path)
                adm_sess = _login_user(admin, ADMIN_EMAIL)
                csrf = adm_sess["csrf_token"]
                self.assertEqual(
                    admin.put("/api/v1/admin/settings", json={"mailing_daily_cap": 50}).status_code,
                    403,
                )
                self.assertEqual(
                    admin.post("/api/v1/admin/mailing/draft", json={"campaign_type": "tuesday_deal"}).status_code,
                    403,
                )

                # 4. Validation bounds -> 422
                bad_payloads = [
                    {"analytics_extra_excluded_emails": ["not-an-email"]},
                    {"mailing_daily_cap": 10, "mailing_alerts_reserve": 15},
                    {"mailing_daily_cap": -5},
                    {"mailing_alerts_reserve": -1},
                    {"mailing_weekly_user_cap": 0},
                    {"mailing_daily_cap": True},
                ]
                for bad in bad_payloads:
                    r_bad = admin.put(
                        "/api/v1/admin/settings", json=bad, headers={"X-CSRF-Token": csrf}
                    )
                    self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {bad}, got {r_bad.status_code}")

                # Confirm required on /send
                dr = admin.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "tuesday_deal"},
                    headers={"X-CSRF-Token": csrf},
                )
                cid = dr.json()["campaign"]["id"]
                self.assertEqual(
                    admin.post(
                        f"/api/v1/admin/mailing/campaigns/{cid}/send",
                        json={"confirm": False},
                        headers={"X-CSRF-Token": csrf},
                    ).status_code,
                    422,
                )

                # 5. Exclusion integration: Analytics + Demand Heatmap with immediate cache invalidation
                u_norm_1 = _create_opted_in_user(db_path, "norm1@gmail.com")
                u_norm_2 = _create_opted_in_user(db_path, "norm2@gmail.com")
                u_qa = _create_opted_in_user(db_path, "qa.tester@gmail.com")

                today = datetime.now(UTC).date()
                today_iso = today.isoformat()
                future_month_date = (today.replace(day=1) + timedelta(days=45))
                future_ym = future_month_date.strftime("%Y-%m")

                an = admin.router.analytics_service
                for idx, uid in enumerate((u_norm_1["id"], u_norm_2["id"], u_qa["id"]), start=1):
                    an.record_event(
                        event_type="search_executed",
                        user_id=uid,
                        visitor_day_hash_override=f"{idx:032d}",
                        destination_iata="ATH",
                        travel_month=future_ym,
                        metadata={"trigger": "user"},
                        event_date_override=today_iso,
                        skip_bots=False,
                    )

                # Before excluding qa.tester@gmail.com:
                # - Analytics summary sees 3 searches
                # - Demand heatmap sees active ATH cell in future_ym (3 unique actors >= k_min=3)
                sum_before = admin.get("/api/v1/admin/analytics/summary?range=7d").json()
                self.assertEqual(sum_before["kpis"]["total_searches"], 3)

                def _ath_cell(hm_payload: dict[str, Any]) -> dict[str, Any]:
                    rows = hm_payload.get("rows") or []
                    ath_row = next((r for r in rows if r.get("destination_iata") == "ATH"), None)
                    self.assertIsNotNone(ath_row, "Expected ATH row in demand heatmap")
                    return (ath_row.get("cells") or {}).get(future_ym) or {}

                hm_before = admin.get("/api/v1/demand/heatmap?mode=months").json()
                cell_before = _ath_cell(hm_before)
                self.assertNotEqual(
                    cell_before.get("heat_tier"),
                    "INSUFFICIENT_DATA",
                    f"Expected scored ATH cell before exclusion, got {cell_before}",
                )
                self.assertGreater(int(cell_before.get("heat_score") or 0), 0)

                # Persist analytics_extra_excluded_emails = ["QA.Tester@Gmail.com"]
                r_excl = admin.put(
                    "/api/v1/admin/settings",
                    json={
                        "analytics_default_exclude_admin": True,
                        "analytics_extra_excluded_emails": ["QA.Tester@Gmail.com"],
                    },
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(r_excl.status_code, 200, r_excl.text)
                self.assertEqual(
                    r_excl.json()["settings"]["analytics_extra_excluded_emails"],
                    ["qa.tester@gmail.com"],
                )

                # Immediately after PUT:
                # - Analytics summary (with omitted exclude_admin) drops to 2 searches
                # - Demand heatmap cache on the same router is invalidated and ATH drops below k_min=3 -> INSUFFICIENT_DATA!
                sum_after = admin.get("/api/v1/admin/analytics/summary?range=7d").json()
                self.assertEqual(sum_after["kpis"]["total_searches"], 2)

                hm_after = admin.get("/api/v1/demand/heatmap?mode=months").json()
                cell_after = _ath_cell(hm_after)
                self.assertEqual(
                    cell_after.get("heat_tier"),
                    "INSUFFICIENT_DATA",
                    f"Extra excluded email must immediately filter out /api/v1/demand/heatmap, got {cell_after}",
                )
                self.assertEqual(int(cell_after.get("heat_score") or 0), 0)

                # Flipping analytics_default_exclude_admin=False makes omitted exclude_admin include qa.tester again (3)
                r_inc = admin.put(
                    "/api/v1/admin/settings",
                    json={"analytics_default_exclude_admin": False},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(r_inc.status_code, 200)
                sum_included = admin.get("/api/v1/admin/analytics/summary?range=7d").json()
                self.assertEqual(sum_included["kpis"]["total_searches"], 3)


# ===========================================================================
# 7. Schema Sync & Consumer/Admin UI Static Contract Tests
# ===========================================================================


class TestSchemaParityAndFrontendStaticContracts(unittest.TestCase):
    def test_schema_sql_byte_for_byte_parity(self) -> None:
        s1 = (PROJECT_ROOT / "backend" / "app" / "storage_cache" / "schema.sql").read_bytes()
        s2 = (PROJECT_ROOT / "backend" / "app" / "db" / "schema.sql").read_bytes()
        self.assertEqual(s1, s2, "storage_cache/schema.sql and db/schema.sql MUST be byte-for-byte identical")

    def test_consumer_and_admin_ui_static_contracts_and_bidi_safety(self) -> None:
        index_html = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        app_js = (PROJECT_ROOT / "frontend" / "src" / "app.js").read_text(encoding="utf-8")
        app_css = (PROJECT_ROOT / "frontend" / "src" / "styles" / "app.css").read_text(encoding="utf-8")
        m6_js = (PROJECT_ROOT / "frontend" / "src" / "m6_features.js").read_text(encoding="utf-8")
        email_py = (PROJECT_ROOT / "backend" / "app" / "email_templates.py").read_text(encoding="utf-8")

        # Consumer UI Opt-In & Banner DOM contracts
        for token in (
            'id="marketing-optin-banner"',
            'id="input-marketing-opt-in"',
            'id="input-marketing-topic-tuesday"',
            'id="input-marketing-topic-hot"',
            'id="input-marketing-topic-holidays"',
            'id="btn-marketing-banner-accept"',
            'id="btn-marketing-banner-decline"',
            'id="btn-marketing-banner-close"',
        ):
            self.assertIn(token, index_html, f"Missing {token} in frontend/index.html")

        # Consumer deep-link & banner hooks in app.js
        for token in (
            "marketing-optin-banner",
            "input-marketing-opt-in",
            "normalizeDestCodeForUiSelect",
        ):
            self.assertIn(token, app_js, f"Missing {token} in frontend/src/app.js")

        # Admin Control Tower Mailing & Settings UI contracts
        for token in (
            "atc-tab-mailing",
            "atc-tab-settings",
            "atc-tabpanel-mailing",
            "atc-tabpanel-settings",
            "atc-mailing-preview-frame",
            'sandbox=""',
            "previewFrame.srcdoc",
            "atc-toggle-tuesday-deal",
            "atc-toggle-exclude-admins",
            "atc-extra-excluded-input",
            "atc-mailing-send-confirm-bar",
        ):
            self.assertIn(token, m6_js, f"Missing {token} in frontend/src/m6_features.js")
        self.assertNotIn("window.confirm(", m6_js)

        # Hard BiDi regex invariant on app.css
        self.assertEqual(
            re.findall(r"(?i)(left|right|ellipsis)", app_css),
            [],
            "BiDi violation: found forbidden left/right/ellipsis in frontend/src/styles/app.css",
        )

        # Zero forbidden design-system colors in email_templates.py
        self.assertIsNone(
            _FORBIDDEN_HEX_RE.search(email_py),
            "Forbidden design system color/token found in backend/app/email_templates.py",
        )


# ===========================================================================
# 8. Gate-2 Permanent Regression Tests
# ===========================================================================


class TestGate2NewsletterRegressions(unittest.TestCase):
    def test_partial_campaign_resume_after_transient_failed_smtp_promotes_row_and_prevents_duplicates(self) -> None:
        """Resuming a PARTIAL campaign retries FAILED_SMTP rows, promotes them, and blocks 3rd dispatch (409)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "smtp_retry.db"
            with _EnvCtx(_base_test_env()):
                admin_cli = VacationPlannerTestClient(db_path=db_path)
                sess_adm = _login_user(admin_cli, ADMIN_EMAIL)
                csrf = sess_adm["csrf_token"]
                admin_cli.router.repository.update_user_notifications(
                    sess_adm["user"]["id"], preferences={"marketing_opt_in": False}
                )

                u1 = _create_opted_in_user(db_path, "retry.u1@gmail.com", locale="he")
                u2 = _create_opted_in_user(db_path, "retry.u2@gmail.com", locale="en")

                dr = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "tuesday_deal", "as_of": "2026-11-24"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(dr.status_code, 200, dr.text)
                camp_id = dr.json()["campaign"]["id"]

                # Run 1: fail SMTP strictly for retry.u2@gmail.com -> PARTIAL (sent=1, failed=1)
                email_svc = admin_cli.router.share_email_service
                email_svc.clear_test_outbox()
                orig_send = email_svc.send_raw_email

                def _flaky_send(*args: Any, **kwargs: Any) -> dict[str, Any]:
                    recips = kwargs.get("recipients") or []
                    if any(str(r).lower() == "retry.u2@gmail.com" for r in recips):
                        raise ShareEmailError(502, "Transient SMTP timeout", error_code="smtp_timeout")
                    return orig_send(*args, **kwargs)

                email_svc.send_raw_email = _flaky_send  # type: ignore[method-assign]
                try:
                    r1 = admin_cli.post(
                        f"/api/v1/admin/mailing/campaigns/{camp_id}/send",
                        json={"confirm": True, "sync": True},
                        headers={"X-CSRF-Token": csrf},
                    )
                finally:
                    email_svc.send_raw_email = orig_send  # type: ignore[method-assign]

                self.assertEqual(r1.status_code, 200, r1.text)
                c1 = r1.json()["campaign"]
                self.assertEqual(c1["status"], "PARTIAL")
                self.assertEqual(c1["sent_count"], 1)
                self.assertEqual(c1["failed_count"], 1)
                self.assertEqual(len(email_svc.get_test_outbox()), 1)
                self.assertEqual(email_svc.get_test_outbox()[0]["recipients"], ["retry.u1@gmail.com"])

                d1_by_uid = {
                    d["user_id"]: d["delivery_status"]
                    for d in admin_cli.router.repository.list_campaign_deliveries(camp_id)
                }
                self.assertEqual(d1_by_uid.get(u1["id"]), "TEST_OUTBOX")
                self.assertEqual(d1_by_uid.get(u2["id"]), "FAILED_SMTP")

                # Run 2: restore SMTP and resume -> SENT (sent=2, failed=0), u2 promoted, u1 NOT duplicated!
                email_svc.clear_test_outbox()
                r2 = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{camp_id}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                c2 = r2.json()["campaign"]
                self.assertEqual(c2["status"], "SENT")
                self.assertEqual(c2["sent_count"], 2)
                self.assertEqual(c2["failed_count"], 0)
                outbox2 = email_svc.get_test_outbox()
                self.assertEqual(len(outbox2), 1)
                self.assertEqual(outbox2[0]["recipients"], ["retry.u2@gmail.com"])
                d2_by_uid = {
                    d["user_id"]: d["delivery_status"]
                    for d in admin_cli.router.repository.list_campaign_deliveries(camp_id)
                }
                self.assertIn(d2_by_uid.get(u2["id"]), ("TEST_OUTBOX", "SENT"))

                # Run 3: attempting dispatch again -> 409 and 0 duplicates in test_outbox
                email_svc.clear_test_outbox()
                r3 = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{camp_id}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(r3.status_code, 409)
                self.assertEqual(len(email_svc.get_test_outbox()), 0)

    def test_tuesday_deal_clamps_return_leg_to_period_end_date(self) -> None:
        """Tuesday deal selector must reject pairs whose return leg falls after period end_date."""
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = SQLiteRepository(db_path=Path(tmpdir) / "tue_ret_clamp.db", auto_seed=False)
            try:
                selector = IdealVacationSelector(repo)
                as_of = date(2026, 11, 24)
                p_start = date(2026, 12, 1)
                p_end = date(2026, 12, 10)

                # Outbound inside [2026-12-01, 2026-12-10], return strictly AFTER 2026-12-10 (2026-12-13)
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 8),
                    ret_date=date(2026, 12, 13),
                    cabin="ECONOMY",
                    points=12000,
                    flight_prefix="LY38",
                )
                rejected = selector.select_best_trip(
                    "FCO",
                    campaign_type="tuesday_deal",
                    window_start=p_start,
                    window_end=p_end,
                    cabins=("ECONOMY",),
                    discount_pct=50,
                    as_of_date=as_of,
                )
                self.assertIsNone(
                    rejected,
                    "Tuesday deal spotlight must reject itinerary whose return date exceeds period end_date",
                )

                # Add pair with return_date <= end_date (2026-12-10) -> MUST be accepted
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 5),
                    ret_date=date(2026, 12, 10),
                    cabin="ECONOMY",
                    points=12000,
                    flight_prefix="LY39",
                )
                accepted = selector.select_best_trip(
                    "FCO",
                    campaign_type="tuesday_deal",
                    window_start=p_start,
                    window_end=p_end,
                    cabins=("ECONOMY",),
                    discount_pct=50,
                    as_of_date=as_of,
                )
                self.assertIsNotNone(accepted)
                self.assertEqual(accepted["dep_date"], "2026-12-05")
                self.assertEqual(accepted["ret_date"], "2026-12-10")
                self.assertLessEqual(accepted["ret_date"], p_end.isoformat())
            finally:
                repo.close()

    def test_tuesday_resync_when_existing_campaign_is_partial_does_not_create_duplicate_campaign(self) -> None:
        """Re-syncing a Tuesday deal while that date's campaign is PARTIAL must not create a 2nd campaign or resend."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "tue_resync_partial.db"
            with _EnvCtx(_base_test_env()):
                admin_cli = VacationPlannerTestClient(db_path=db_path)
                sess_adm = _login_user(admin_cli, ADMIN_EMAIL)
                csrf = sess_adm["csrf_token"]
                repo = admin_cli.router.repository
                ns = admin_cli.router.newsletter_service

                repo.update_user_notifications(
                    sess_adm["user"]["id"], preferences={"marketing_opt_in": False}
                )
                _create_opted_in_user(db_path, "tue.sub1@gmail.com", locale="he")
                _create_opted_in_user(db_path, "tue.sub2@gmail.com", locale="he")

                deal_payload = {
                    "deal_date": "2026-11-24",
                    "discount_pct": 50,
                    "headline_he": "מבצע יום שלישי — 50% הנחה",
                    "subtitle_he": "טיסות בונוס",
                    "periods": [
                        {
                            "period_index": 0,
                            "label_he": "דצמבר 2026",
                            "start_date": "2026-12-01",
                            "end_date": "2026-12-20",
                            "economy_destinations": [
                                {"search_code": "ATH", "airport_iatas": ["ATH"], "city_he": "אתונה", "city_en": "Athens"}
                            ],
                            "premium_destinations": [],
                            "business_destinations": [],
                            "destinations": [
                                {"search_code": "ATH", "airport_iatas": ["ATH"], "city_he": "אתונה", "city_en": "Athens"}
                            ],
                        }
                    ],
                }
                repo.upsert_elal_tuesday_deal(deal_payload)

                # Set daily_cap=2, alerts_reserve=1 -> budget=1 -> dispatch becomes PARTIAL (1 sent, 1 SKIPPED_QUOTA)
                admin_cli.put(
                    "/api/v1/admin/settings",
                    json={
                        "mailing_daily_cap": 2,
                        "mailing_alerts_reserve": 1,
                        "mailing_tuesday_auto_send": False,
                    },
                    headers={"X-CSRF-Token": csrf},
                )
                draft = ns.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=date(2026, 11, 24),
                    deal_override=deal_payload,
                )
                camp_id = draft["campaign"]["id"]
                utm_camp = draft["campaign"]["utm_campaign"]
                disp = ns.dispatch_campaign(camp_id, base_url=BASE_URL, async_dispatch=False)
                self.assertEqual(disp["campaign"]["status"], "PARTIAL")

                # Now raise cap and enable mailing_tuesday_auto_send=True, then re-trigger on_tuesday_deal_synced
                admin_cli.put(
                    "/api/v1/admin/settings",
                    json={
                        "mailing_daily_cap": 50,
                        "mailing_alerts_reserve": 5,
                        "mailing_tuesday_auto_send": True,
                    },
                    headers={"X-CSRF-Token": csrf},
                )
                admin_cli.router.share_email_service.clear_test_outbox()
                ns.on_tuesday_deal_synced(deal_payload, base_url=BASE_URL)

                all_tue = [
                    c for c in repo.list_email_campaigns(limit=50, include_onboarding=False)
                    if c["campaign_type"] == "tuesday_deal" and c["utm_campaign"] == utm_camp
                ]
                self.assertEqual(
                    len(all_tue),
                    1,
                    f"Expected exactly 1 Tuesday campaign for {utm_camp}, found {len(all_tue)}",
                )
                self.assertEqual(
                    len(admin_cli.router.share_email_service.get_test_outbox()),
                    0,
                    "Re-sync while PARTIAL must not auto-send duplicate emails",
                )

    def test_build_email_utm_url_and_optin_url_reject_non_http_schemes(self) -> None:
        """Non-HTTP(S) schemes like javascript: and data: must never leak into rendered href attributes."""
        for hostile in ("javascript:alert(6)", "JAVASCRIPT:alert(7)", "data:text/html,hi", "data:text/html,<script>1</script>"):
            built = build_email_utm_url(
                BASE_URL,
                hostile,
                utm_medium="email_optin",
                utm_campaign="opt_in_invite_2026-11-24",
                utm_content="cta_optin_oneclick",
            )
            self.assertNotIn("javascript:", built.lower())
            self.assertNotIn("data:", built.lower())
            self.assertTrue(built.startswith(("http://", "https://")), f"Unsafe built URL: {built}")

            for loc in ("he", "en"):
                _, html_doc = render_campaign_email(
                    campaign_type="opt_in_invite",
                    locale=loc,
                    subject="הזמנה לדיוור",
                    preview_text="הזמנה",
                    intro="הצטרפו אלינו",
                    payload={"utm_campaign": "opt_in_invite_2026-11-24"},
                    base_url=BASE_URL,
                    unsubscribe_url=f"{BASE_URL}/api/v1/mailing/unsubscribe/tok-safe",
                    opt_in_url=hostile,
                )
                for href in _HREF_RE.findall(html_doc):
                    low = href.strip().lower()
                    self.assertNotIn("javascript:", low, f"Leaked javascript: in href={href}")
                    self.assertNotIn("data:", low, f"Leaked data: in href={href}")


# ===========================================================================
# 9. Option A ("Light Golden Hour Letter") Redesign, Copy & Brand Contracts
# ===========================================================================


_FORBIDDEN_COPY_RE = re.compile(
    r"(?i)צייד|bonus\s+hunter|חינם\s+לנצח|free\s+forever|מפת\s+החום|כולם\s+מחפשים"
)
_FACEBOOK_OFFICIAL_URL = "https://www.facebook.com/profile.php?id=61598063930318"
_INSTAGRAM_OFFICIAL_URL = "https://www.instagram.com/bonusflights_il/"
_ICON_IMG_TAG_RE = re.compile(r"<img\b[^>]*icon-192\.png[^>]*>", re.IGNORECASE)
_BARE_SITE_HREF_RE = re.compile(r'href="https?://bonusflights\.co\.il/?"', re.IGNORECASE)


class TestOptionAEmailRedesignAndCopyContracts(unittest.TestCase):
    def _assert_clean_copy_and_brand_doc(
        self,
        *,
        label: str,
        locale: str,
        subject: str,
        plain_text: str,
        html_doc: str,
        check_subject_len: bool = True,
    ) -> None:
        if check_subject_len:
            self.assertLessEqual(
                len(subject),
                42,
                f"{label}/{locale} subject exceeds 42 chars ({len(subject)}): {subject!r}",
            )
        for kind, blob in (("subject", subject), ("plain_text", plain_text), ("html", html_doc)):
            m_copy = _FORBIDDEN_COPY_RE.search(blob)
            if m_copy is not None:
                self.fail(f"Forbidden copy {m_copy.group(0)!r} in {label}/{locale} ({kind})")
            m_hex = _FORBIDDEN_HEX_RE.search(blob)
            if m_hex is not None:
                self.fail(f"Forbidden color/token {m_hex.group(0)!r} in {label}/{locale} ({kind})")
            self.assertNotIn(
                "email-sunset-banner.png",
                blob,
                f"Deprecated sunset banner referenced in {label}/{locale} ({kind})",
            )
            self.assertNotRegex(
                blob,
                r"\bBonusFlights\b|\bBONUSFLIGHTS\b",
                f"Uppercase brand wordmark found in {label}/{locale} ({kind})",
            )

        # Dark-mode-safe Website-matched Riviera Blue header invariants:
        # - PNG wordmark + PNG emblem over palm-shadow header (zero HTML text over PNG that Gmail iOS inverts!)
        # - Zero CSS linear-gradient on email surfaces/stubs/buttons (prevents Gmail iOS invisible white-on-cream text!)
        self.assertIn("background-color:#092747", html_doc, f"Missing Riviera #092747 header base in {label}/{locale}")
        expected_bg = "email-header-bg-ltr.png" if locale == "en" else "email-header-bg.png"
        self.assertIn(expected_bg, html_doc, f"Missing {expected_bg} in {label}/{locale}")
        self.assertIn("email-wordmark.png", html_doc, f"Missing dark-mode-safe email-wordmark.png in {label}/{locale}")
        self.assertIn('alt="bonusflights"', html_doc, f"Missing alt=bonusflights fallback in {label}/{locale}")
        self.assertIn("#FFD166", html_doc, f"Missing #FFD166 accent in {label}/{locale}")
        self.assertIn("color-scheme", html_doc, f"Missing dark mode color-scheme meta in {label}/{locale}")
        self.assertNotIn(
            "linear-gradient(",
            html_doc,
            f"CSS linear-gradient breaks Gmail iOS Dark Mode contrast in {label}/{locale}",
        )

        # Logo alt="" (avoid duplicate text when images blocked) & no bare non-UTM header link
        icon_imgs = _ICON_IMG_TAG_RE.findall(html_doc)
        self.assertGreaterEqual(len(icon_imgs), 1, f"Missing icon-192.png logo in {label}/{locale}")
        for img_tag in icon_imgs:
            self.assertRegex(img_tag, r'\balt=""', f"Logo img must have empty alt=\"\" in {label}/{locale}: {img_tag}")
        self.assertIsNone(
            re.search(r"<a\b[^>]*>\s*<img\b[^>]*icon-192\.png", html_doc, re.IGNORECASE),
            f"Header logo must not be wrapped in a bare link in {label}/{locale}",
        )
        self.assertIsNone(
            _BARE_SITE_HREF_RE.search(html_doc),
            f"Found bare non-UTM site link in {label}/{locale}",
        )

        # Official footer & disclaimer invariants
        self.assertIn(_FACEBOOK_OFFICIAL_URL, html_doc, f"Missing Facebook URL in {label}/{locale}")
        self.assertIn(_INSTAGRAM_OFFICIAL_URL, html_doc, f"Missing Instagram URL in {label}/{locale}")
        if locale == "he":
            self.assertIn('dir="rtl"', html_doc)
            self.assertIn("עצמאי", html_doc)
            self.assertIn("עצמאי", plain_text)
        else:
            self.assertIn('dir="ltr"', html_doc)
            self.assertIn("independent", html_doc.lower())
            self.assertIn("independent", plain_text.lower())

    def test_option_a_shell_assets_june_abbreviation_and_boarding_pass_invariants(self) -> None:
        # 1. Sunset banner asset deleted from disk and absent from both backend modules
        self.assertFalse(
            (PROJECT_ROOT / "frontend" / "public" / "email-sunset-banner.png").exists(),
            "Deprecated frontend/public/email-sunset-banner.png must be deleted",
        )
        for rel_path in ("backend/app/email_templates.py", "backend/app/newsletter_service.py"):
            src = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
            self.assertNotIn("email-sunset-banner.png", src, f"Sunset banner reference in {rel_path}")
            self.assertIsNone(_FORBIDDEN_HEX_RE.search(src), f"Forbidden color/token in {rel_path}")
            self.assertNotIn("צייד", src, f"Forbidden Hebrew word 'צייד' in {rel_path}")
            self.assertNotIn("חינם לנצח", src, f"Forbidden 'חינם לנצח' in {rel_path}")
            self.assertNotIn("free forever", src.lower(), f"Forbidden 'free forever' in {rel_path}")

        # 2. Render Boarding Pass with a June trip (verify "יונ׳" abbreviation & RTL/LTR arrows) + Tuesday 2-col table
        june_trip = {
            "dest_iata": "FCO",
            "ui_dest_code": "ROM",
            "city_he": "רומא",
            "city_en": "Rome",
            "dep_date": "2027-06-03",
            "ret_date": "2027-06-07",
            "nights": 4,
            "cabin": "ECONOMY",
            "seats": 2,
            "workdays_cost": 1,
            "points_per_ticket": 24000,
            "discounted_points_per_ticket": 14400,
            "discount_pct": 40,
        }
        deal_payload = {
            "utm_medium": "email_tuesday",
            "utm_campaign": "tuesday_deal_2027-06-01",
            "deal_date": "2027-06-01",
            "discount_pct": 40,
            "spotlight": june_trip,
            "deal": {
                "deal_date": "2027-06-01",
                "discount_pct": 40,
                "periods": [
                    {
                        "period_index": 0,
                        "label_he": "1–20 ביונ׳ 2027",
                        "start_date": "2027-06-01",
                        "end_date": "2027-06-20",
                        "economy_destinations": [
                            {"search_code": "ROM", "airport_iatas": ["FCO"], "city_he": "רומא", "city_en": "Rome"}
                        ],
                        "premium_destinations": [],
                        "business_destinations": [],
                    }
                ],
            },
        }
        plain_he, html_he = render_campaign_email(
            campaign_type="tuesday_deal",
            locale="he",
            subject="רומא פנויה היום ב-40% נקודות",
            preview_text="מבצע 40% נקודות להיום בלבד.",
            intro="מבצע 40% הנקודות של אל על פתוח להיום בלבד.",
            payload=deal_payload,
            base_url=BASE_URL,
            unsubscribe_url=f"{BASE_URL}/api/v1/mailing/unsubscribe/tok-june",
        )
        plain_en, html_en = render_campaign_email(
            campaign_type="tuesday_deal",
            locale="en",
            subject="Rome open today (40% off)",
            preview_text="40% off points today only.",
            intro="EL AL's 40% points deal is open today only.",
            payload=deal_payload,
            base_url=BASE_URL,
            unsubscribe_url=f"{BASE_URL}/api/v1/mailing/unsubscribe/tok-june",
        )

        self._assert_clean_copy_and_brand_doc(
            label="tuesday_june_render", locale="he", subject="רומא פנויה היום ב-40% נקודות", plain_text=plain_he, html_doc=html_he
        )
        self._assert_clean_copy_and_brand_doc(
            label="tuesday_june_render", locale="en", subject="Rome open today (40% off)", plain_text=plain_en, html_doc=html_en
        )
        # Hebrew June abbreviation "יונ׳" and RTL date arrow ← / &larr;
        self.assertIn("יונ׳", html_he)
        self.assertIn("יונ׳", plain_he)
        self.assertTrue("&larr;" in html_he or "←" in html_he, "Hebrew Boarding Pass must use RTL date arrow ←")
        self.assertTrue("&rarr;" in html_en or "→" in html_en, "English Boarding Pass must use LTR date arrow →")
        # Boarding Pass stub & Tuesday 2-column table preserved
        self.assertIn("#DAC9A7", html_he)
        self.assertIn("#0B6EB5", html_he)
        self.assertIn("40%", html_he)
        self.assertIn("40%", html_en)
        self.assertIn("תיירים", html_he)
        self.assertIn("Economy", html_en)

    def test_all_5_campaigns_edge_cases_and_live_onboarding_steps_subjects_le_42_and_copy_guardrails(self) -> None:
        # A. Live _ONBOARDING_STEPS (HE & EN, definitions + rendered HTML & plain_text)
        self.assertEqual(sorted(_ONBOARDING_STEPS.keys()), [1, 2, 3])
        for step_num, step in _ONBOARDING_STEPS.items():
            for loc in ("he", "en"):
                subj = step[f"subject_{loc}"]
                prev = step[f"preview_{loc}"]
                intro = step[f"intro_{loc}"]
                plain, html_doc = render_campaign_email(
                    campaign_type=step["campaign_type"],
                    locale=loc,
                    subject=subj,
                    preview_text=prev,
                    intro=intro,
                    payload={"utm_campaign": step["utm_campaign"]},
                    base_url=BASE_URL,
                    unsubscribe_url=f"{BASE_URL}/api/v1/mailing/unsubscribe/tok-onb-{step_num}",
                )
                self._assert_clean_copy_and_brand_doc(
                    label=f"onboarding_step_{step_num}",
                    locale=loc,
                    subject=subj,
                    plain_text=plain + "\n" + prev,
                    html_doc=html_doc,
                )

        # B. All 5 broadcast campaigns across edge cases (n=0, n=1, n>=2, long destinations, long holidays, has_deal=False, dynamic discount, FCO/ROM dedupe)
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "option_a_edges.db"
            with _EnvCtx(_base_test_env()):
                cli = VacationPlannerTestClient(db_path=db_path)
                repo = cli.router.repository
                ns = cli.router.newsletter_service

                def _check_draft(label: str, draft_res: dict[str, Any]) -> dict[str, Any]:
                    camp = draft_res["campaign"]
                    meta = json.loads(camp["metadata_json"])
                    for loc in ("he", "en"):
                        subj = camp[f"subject_{loc}"]
                        prev = camp[f"preview_text_{loc}"]
                        intro = camp[f"intro_{loc}"]
                        html_doc = camp[f"html_snapshot_{loc}"]
                        plain, _ = render_campaign_email(
                            campaign_type=camp["campaign_type"],
                            locale=loc,
                            subject=subj,
                            preview_text=prev,
                            intro=intro,
                            payload=meta,
                            base_url=BASE_URL,
                            unsubscribe_url=f"{BASE_URL}/api/v1/mailing/unsubscribe/tok-edge",
                            opt_in_url=f"{BASE_URL}/api/v1/mailing/opt-in/tok-optin",
                        )
                        self._assert_clean_copy_and_brand_doc(
                            label=label,
                            locale=loc,
                            subject=subj,
                            plain_text=plain + "\n" + prev,
                            html_doc=html_doc,
                        )
                    return camp

                # 1. opt_in_invite
                _check_draft(
                    "opt_in_invite",
                    ns.create_or_refresh_draft(
                        campaign_type="opt_in_invite",
                        base_url=BASE_URL,
                        as_of_date=date(2026, 11, 24),
                    ),
                )

                # 2. tuesday_deal with has_deal=False (no deal synced in DB)
                camp_no_deal = _check_draft(
                    "tuesday_no_deal",
                    ns.create_or_refresh_draft(
                        campaign_type="tuesday_deal",
                        base_url=BASE_URL,
                        as_of_date=date(2026, 11, 24),
                    ),
                )
                self.assertIn("לא סונכרן", camp_no_deal["intro_he"])
                self.assertIn("no tuesday deal", camp_no_deal["intro_en"].lower())

                # 3. tuesday_deal with dynamic 40% discount and spotlight=None
                deal_40_no_spot = {
                    "deal_date": "2026-11-24",
                    "discount_pct": 40,
                    "periods": [
                        {
                            "period_index": 0,
                            "label_he": "דצמבר 2026",
                            "start_date": "2026-12-01",
                            "end_date": "2026-12-20",
                            "economy_destinations": [
                                {"search_code": "ATH", "airport_iatas": ["ATH"], "city_he": "אתונה", "city_en": "Athens"}
                            ],
                            "premium_destinations": [],
                            "business_destinations": [],
                        }
                    ],
                }
                camp_40_no_spot = _check_draft(
                    "tuesday_40_no_spot",
                    ns.create_or_refresh_draft(
                        campaign_type="tuesday_deal",
                        base_url=BASE_URL,
                        as_of_date=date(2026, 11, 24),
                        deal_override=deal_40_no_spot,
                    ),
                )
                self.assertIn("40%", camp_40_no_spot["subject_he"])
                self.assertIn("40%", camp_40_no_spot["subject_en"])
                self.assertIn("40%", camp_40_no_spot["intro_he"])
                self.assertIn("40%", camp_40_no_spot["intro_en"])
                self.assertNotIn("50%", camp_40_no_spot["subject_he"])
                self.assertNotIn("50%", camp_40_no_spot["subject_en"])

                # 4. tuesday_deal: FLL ("פורט לודרדייל" / "Fort Lauderdale") spotlight with other_count=0, 1, and deduped 2 (FCO+ROM)
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FLL",
                    dep_date=date(2026, 12, 1),
                    ret_date=date(2026, 12, 11),  # 10 nights (>= 8 long-haul floor)
                    cabin="ECONOMY",
                    points=35000,
                    flight_prefix="LY02",
                )
                fll_item = {"search_code": "FLL", "airport_iatas": ["FLL"], "city_he": "פורט לודרדייל", "city_en": "Fort Lauderdale"}
                rom_item = {"search_code": "ROM", "airport_iatas": ["FCO"], "city_he": "רומא", "city_en": "Rome"}
                fco_dup_item = {"search_code": "FCO", "airport_iatas": ["FCO"], "city_he": "רומא", "city_en": "Rome"}
                ath_item = {"search_code": "ATH", "airport_iatas": ["ATH"], "city_he": "אתונה", "city_en": "Athens"}

                for tag, econ_list, exp_substr_he, exp_substr_en in (
                    ("tuesday_fll_other_0", [fll_item], "40%", "40%"),
                    ("tuesday_fll_other_1", [fll_item, ath_item], "יעד אחד", "1 route"),
                    ("tuesday_fll_dedupe_2", [fll_item, rom_item, fco_dup_item, ath_item], "ועוד 2 יעדים", "+ 2 routes"),
                ):
                    c = _check_draft(
                        tag,
                        ns.create_or_refresh_draft(
                            campaign_type="tuesday_deal",
                            base_url=BASE_URL,
                            as_of_date=date(2026, 11, 24),
                            deal_override={
                                "deal_date": "2026-11-24",
                                "discount_pct": 40,
                                "periods": [
                                    {
                                        "period_index": 0,
                                        "label_he": "דצמבר 2026",
                                        "start_date": "2026-12-01",
                                        "end_date": "2026-12-20",
                                        "economy_destinations": econ_list,
                                        "premium_destinations": [],
                                        "business_destinations": [],
                                    }
                                ],
                            },
                        ),
                    )
                    self.assertIn(exp_substr_he, c["subject_he"], f"{tag}: {c['subject_he']!r}")
                    self.assertIn(exp_substr_en, c["subject_en"], f"{tag}: {c['subject_en']!r}")
                    self.assertIn("40%", c["html_snapshot_he"])
                    self.assertIn("40%", c["html_snapshot_en"])

                # 4b. tuesday_deal: FCO/ROM as spotlight itself + FCO duplicate + ATH + VIE -> other_count == 2 (not 3!)
                _seed_live_bonus_pair(
                    repo,
                    dest_iata="FCO",
                    dep_date=date(2026, 12, 3),
                    ret_date=date(2026, 12, 7),
                    cabin="ECONOMY",
                    points=12000,
                    flight_prefix="LY38",
                )
                vie_item = {"search_code": "VIE", "airport_iatas": ["VIE"], "city_he": "וינה", "city_en": "Vienna"}
                c_rom_dedupe = _check_draft(
                    "tuesday_rom_spotlight_fco_dedupe",
                    ns.create_or_refresh_draft(
                        campaign_type="tuesday_deal",
                        base_url=BASE_URL,
                        as_of_date=date(2026, 11, 24),
                        deal_override={
                            "deal_date": "2026-11-24",
                            "discount_pct": 50,
                            "periods": [
                                {
                                    "period_index": 0,
                                    "label_he": "דצמבר 2026",
                                    "start_date": "2026-12-01",
                                    "end_date": "2026-12-20",
                                    "economy_destinations": [rom_item, fco_dup_item, ath_item, vie_item],
                                    "premium_destinations": [],
                                    "business_destinations": [],
                                }
                            ],
                        },
                    ),
                )
                self.assertIn("ועוד 2 יעדים", c_rom_dedupe["subject_he"], c_rom_dedupe["subject_he"])
                self.assertIn("+ 2 routes", c_rom_dedupe["subject_en"], c_rom_dedupe["subject_en"])

                # 5. heatmap_hot_drop on long destination FLL (with spotlight & without spotlight)
                _check_draft(
                    "heatmap_fll_with_spot",
                    ns.create_or_refresh_draft(
                        campaign_type="heatmap_hot_drop",
                        base_url=BASE_URL,
                        as_of_date=date(2026, 11, 24),
                        override_dest="FLL",
                    ),
                )
                # Without spotlight (future date where FLL has no seeded flights)
                _check_draft(
                    "heatmap_fll_no_spot",
                    ns.create_or_refresh_draft(
                        campaign_type="heatmap_hot_drop",
                        base_url=BASE_URL,
                        as_of_date=date(2027, 2, 1),
                        override_dest="FLL",
                    ),
                )

                # 6. holiday_radar across n=0, n=1, n>=2 and multiple holidays (Pesach, Yom HaAtzmaut, Shavuot, Sukkot Bridge)
                for h_tag, h_ref in (
                    ("holiday_pesach_n0", date(2027, 2, 15)),
                    ("holiday_atzmaut_n0", date(2027, 4, 1)),
                    ("holiday_shavuot_n0", date(2027, 5, 1)),
                    ("holiday_sukkot_bridge_n0", date(2027, 9, 5)),
                ):
                    _check_draft(
                        h_tag,
                        ns.create_or_refresh_draft(
                            campaign_type="holiday_radar",
                            base_url=BASE_URL,
                            as_of_date=h_ref,
                        ),
                    )

                # Seed 1 destination for Yom HaAtzmaut (n=1), then 2nd destination (n=2)
                # Using as_of_date=2027-04-01 (41 days before 2027-05-12) so auto-selection lands squarely on YOM_HAATZMAUT
                _seed_live_bonus_pair(
                    repo, dest_iata="ATH", dep_date=date(2027, 5, 11), ret_date=date(2027, 5, 15), points=9000, flight_prefix="LY51"
                )
                c_hol_1 = _check_draft(
                    "holiday_atzmaut_n1",
                    ns.create_or_refresh_draft(
                        campaign_type="holiday_radar",
                        base_url=BASE_URL,
                        as_of_date=date(2027, 4, 1),
                    ),
                )
                meta_hol_1 = json.loads(c_hol_1["metadata_json"])
                self.assertEqual(meta_hol_1.get("holiday_code"), "YOM_HAATZMAUT")
                self.assertEqual(len(meta_hol_1.get("picks") or []), 1)
                _seed_live_bonus_pair(
                    repo, dest_iata="VIE", dep_date=date(2027, 5, 11), ret_date=date(2027, 5, 15), points=11000, flight_prefix="LY36"
                )
                c_hol_2 = _check_draft(
                    "holiday_atzmaut_n2",
                    ns.create_or_refresh_draft(
                        campaign_type="holiday_radar",
                        base_url=BASE_URL,
                        as_of_date=date(2027, 4, 1),
                    ),
                )
                meta_hol_2 = json.loads(c_hol_2["metadata_json"])
                self.assertEqual(meta_hol_2.get("holiday_code"), "YOM_HAATZMAUT")
                self.assertEqual(len(meta_hol_2.get("picks") or []), 2)

                # 7. weekend_escape across n=0, n=1, n>=2 (clear availability first so auto-seeded flights don't skew n=0/1/2)
                with repo.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")
                c_wk_0 = _check_draft(
                    "weekend_n0",
                    ns.create_or_refresh_draft(
                        campaign_type="weekend_escape",
                        base_url=BASE_URL,
                        as_of_date=date(2027, 7, 1),
                    ),
                )
                self.assertEqual(len(json.loads(c_wk_0["metadata_json"]).get("picks") or []), 0)
                _seed_live_bonus_pair(
                    repo, dest_iata="ATH", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=9000, flight_prefix="LY55"
                )
                c_wk_1 = _check_draft(
                    "weekend_n1",
                    ns.create_or_refresh_draft(
                        campaign_type="weekend_escape",
                        base_url=BASE_URL,
                        as_of_date=date(2027, 7, 1),
                    ),
                )
                self.assertEqual(len(json.loads(c_wk_1["metadata_json"]).get("picks") or []), 1)
                _seed_live_bonus_pair(
                    repo, dest_iata="LCA", dep_date=date(2027, 7, 15), ret_date=date(2027, 7, 18), points=8000, flight_prefix="LY26"
                )
                c_wk_2 = _check_draft(
                    "weekend_n2",
                    ns.create_or_refresh_draft(
                        campaign_type="weekend_escape",
                        base_url=BASE_URL,
                        as_of_date=date(2027, 7, 1),
                    ),
                )
                self.assertEqual(len(json.loads(c_wk_2["metadata_json"]).get("picks") or []), 2)

    def test_single_draft_per_type_upsert_delete_draft_api_and_stale_pruning(self) -> None:
        """Verify 1 active DRAFT per campaign_type, CSRF-protected DELETE (409 on SENT), and 14-day stale pruning."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "draft_hygiene.db"
            with _EnvCtx(_base_test_env()):
                admin_cli = VacationPlannerTestClient(db_path=db_path)
                sess_adm = _login_user(admin_cli, ADMIN_EMAIL)
                csrf = sess_adm["csrf_token"]
                repo = admin_cli.router.repository

                # 1. Generating opt_in -> tuesday -> opt_in reuses the SAME opt_in DRAFT id (no duplicate rows)
                d_opt1 = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "opt_in_invite"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(d_opt1.status_code, 200)
                opt_id_1 = d_opt1.json()["campaign"]["id"]

                d_tue = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "tuesday_deal", "as_of": "2026-11-24"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(d_tue.status_code, 200)
                tue_id = d_tue.json()["campaign"]["id"]
                self.assertNotEqual(opt_id_1, tue_id)

                d_opt2 = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "opt_in_invite"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(d_opt2.status_code, 200)
                self.assertEqual(d_opt2.json()["campaign"]["id"], opt_id_1)

                # 2. DELETE without CSRF is rejected (403); DELETE with CSRF removes DRAFT
                del_no_csrf = admin_cli.delete(f"/api/v1/admin/mailing/campaigns/{tue_id}")
                self.assertEqual(del_no_csrf.status_code, 403)

                del_ok = admin_cli.delete(
                    f"/api/v1/admin/mailing/campaigns/{tue_id}",
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(del_ok.status_code, 200, del_ok.text)
                self.assertTrue(del_ok.json().get("deleted"))
                self.assertIsNone(repo.get_email_campaign(tue_id))

                # 3. Sending opt_in turns it into SENT; DELETE on SENT returns 409 and preserves campaign
                _create_opted_in_user(db_path, "draft_hygiene_unset@gmail.com", opt_in=False)
                send_res = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{opt_id_1}/send",
                    json={"confirm": True, "sync": True},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(send_res.status_code, 200)
                self.assertEqual(send_res.json()["campaign"]["status"], "SENT")

                del_sent = admin_cli.delete(
                    f"/api/v1/admin/mailing/campaigns/{opt_id_1}",
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(del_sent.status_code, 409)
                self.assertIsNotNone(repo.get_email_campaign(opt_id_1))

                # 4. Pre-existing duplicate drafts & >14-day abandoned drafts are pruned automatically on overview
                old_ts = (datetime.now(UTC) - timedelta(days=20)).isoformat().replace("+00:00", "Z")
                c_old = repo.create_email_campaign(
                    {"campaign_type": "weekend_escape", "status": "DRAFT", "subject_he": "טיוטה ישנה"}
                )
                c_dup1 = repo.create_email_campaign(
                    {"campaign_type": "holiday_radar", "status": "DRAFT", "subject_he": "טיוטה כפולה 1"}
                )
                c_dup2 = repo.create_email_campaign(
                    {"campaign_type": "holiday_radar", "status": "DRAFT", "subject_he": "טיוטה כפולה 2"}
                )
                with repo.connection() as conn:
                    conn.execute(
                        "UPDATE email_campaigns SET created_at = ?, updated_at = ? WHERE id = ?",
                        (old_ts, old_ts, c_old["id"]),
                    )
                    conn.execute(
                        "UPDATE email_campaigns SET updated_at = '2026-12-20T10:00:00Z' WHERE id = ?",
                        (c_dup1["id"],),
                    )
                    conn.execute(
                        "UPDATE email_campaigns SET updated_at = '2026-12-21T10:00:00Z' WHERE id = ?",
                        (c_dup2["id"],),
                    )

                ov = admin_cli.get("/api/v1/admin/mailing/overview")
                self.assertEqual(ov.status_code, 200)
                remaining_ids = {c["id"] for c in ov.json()["recent_campaigns"]}
                self.assertIn(opt_id_1, remaining_ids)      # SENT preserved
                self.assertIn(c_dup2["id"], remaining_ids)  # Newest holiday_radar DRAFT preserved
                self.assertNotIn(c_dup1["id"], remaining_ids)  # Older duplicate holiday_radar DRAFT pruned
                self.assertNotIn(c_old["id"], remaining_ids)   # >14d abandoned DRAFT pruned

                # 5. Deep-link URLs for specific dep+ret trips must enforce flex=0 (exact nights match)
                from backend.app.email_templates import build_trip_deep_link_url
                deep_url = build_trip_deep_link_url(
                    BASE_URL,
                    {"ui_dest_code": "LCA", "dep_date": "2027-04-27", "ret_date": "2027-05-03", "cabin": "ECONOMY"},
                    utm_medium="email_holiday",
                    utm_campaign="holiday_radar_PESACH_2027",
                    utm_content="holiday_pick_3_LCA",
                )
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(deep_url).query)
                self.assertEqual(qs.get("flex"), ["0"])
                self.assertEqual(qs.get("dep"), ["2027-04-27"])
                self.assertEqual(qs.get("ret"), ["2027-05-03"])

                # 6. IdealVacationSelector prefers official award_chart_service FLY CARD rate when available
                class _StubAwardChart:
                    def price_itinerary(self, **kwargs):
                        self.last_kwargs = kwargs
                        return {"flycard_points": 18400, "regular_points": 23000}

                _seed_live_bonus_pair(
                    repo, dest_iata="LCA", dep_date=date(2027, 4, 27), ret_date=date(2027, 5, 3), points=7500, flight_prefix="LY51"
                )
                stub_chart = _StubAwardChart()
                sel_with_chart = IdealVacationSelector(repo, award_chart_service=stub_chart)
                picked = sel_with_chart.select_best_trip(
                    "LCA",
                    campaign_type="holiday_radar",
                    window_start=date(2027, 4, 26),
                    window_end=date(2027, 5, 4),
                    as_of_date=date(2027, 3, 1),
                )
                self.assertIsNotNone(picked)
                self.assertEqual(picked["points_per_ticket"], 18400)
                self.assertEqual(picked["points_tier"], "FLYCARD")
                self.assertEqual(stub_chart.last_kwargs.get("bonus_direction_coverage"), "BOTH_DIRECTIONS")

                # 7. Admin [TEST] opt_in_invite email carries a REAL working signed opt-in & unsub link for the admin user
                d_opt_test = admin_cli.post(
                    "/api/v1/admin/mailing/draft",
                    json={"campaign_type": "opt_in_invite"},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(d_opt_test.status_code, 200)
                opt_test_cid = d_opt_test.json()["campaign"]["id"]
                admin_cli.router.share_email_service.clear_test_outbox()
                t_send = admin_cli.post(
                    f"/api/v1/admin/mailing/campaigns/{opt_test_cid}/test",
                    json={"locale": "he", "recipient_email": ADMIN_EMAIL},
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(t_send.status_code, 200, t_send.text)
                out_msg = admin_cli.router.share_email_service.get_test_outbox()[0]
                m_opt = re.search(r"/api/v1/mailing/opt-in/([A-Za-z0-9_-]+)", out_msg["html_body"])
                self.assertIsNotNone(m_opt, "Expected signed opt-in link in test email")
                self.assertNotEqual(m_opt.group(1), "preview")
                opt_get = admin_cli.get(f"/api/v1/mailing/opt-in/{m_opt.group(1)}")
                self.assertEqual(opt_get.status_code, 200)
                self.assertIn("אישור הצטרפות", opt_get.text)

    def test_weekend_escape_two_tier_european_priority_fallback_and_brand_copy(self) -> None:
        """Tier 1 iconic European city-breaks beat Tier 2 short-haul; Tier 2 fills/falls back cleanly; zero 'בבונוס' copy."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "wk_tiers.db"
            with _EnvCtx(_base_test_env()):
                cli = VacationPlannerTestClient(db_path=db_path)
                repo = cli.router.repository
                ns = cli.router.newsletter_service
                as_of = date(2027, 7, 1)

                with repo.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")

                # Seed Tier 2 (LCA, ATH) + Tier 1 (CDG 2n invalid + 3n valid, AMS 3n, LHR 4n) + blocked (SEZ, BKK)
                _seed_live_bonus_pair(
                    repo, dest_iata="LCA", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=7500, flight_prefix="LY41"
                )
                _seed_live_bonus_pair(
                    repo, dest_iata="ATH", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=8500, flight_prefix="LY54"
                )
                _seed_live_bonus_pair(
                    repo, dest_iata="CDG", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 10), points=15000, flight_prefix="LY31"
                )  # 2 nights -> rejected
                _seed_live_bonus_pair(
                    repo, dest_iata="CDG", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=15000, flight_prefix="LY32"
                )  # 3 nights -> valid Tier 1
                _seed_live_bonus_pair(
                    repo, dest_iata="AMS", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=15000, flight_prefix="LY33"
                )  # 3 nights -> valid Tier 1
                _seed_live_bonus_pair(
                    repo, dest_iata="LHR", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 12), points=16000, flight_prefix="LY31"
                )  # 4 nights -> valid Tier 1
                _seed_live_bonus_pair(
                    repo, dest_iata="SEZ", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=22000, flight_prefix="LY79"
                )
                _seed_live_bonus_pair(
                    repo, dest_iata="BKK", dep_date=date(2027, 7, 8), ret_date=date(2027, 7, 11), points=30000, flight_prefix="LY08"
                )

                # Case 1: 3 Tier-1 European city-breaks available -> ALL 3 picks come from Tier 1 (LCA/ATH excluded)
                res_t1 = ns.create_or_refresh_draft(
                    campaign_type="weekend_escape", base_url=BASE_URL, as_of_date=as_of
                )
                camp_t1 = res_t1["campaign"]
                picks_t1 = json.loads(camp_t1["metadata_json"]).get("picks") or []
                self.assertEqual(len(picks_t1), 3)
                picked_codes = {p["ui_dest_code"] for p in picks_t1}
                self.assertEqual(picked_codes, {"PAR", "AMS", "LON"})
                for p in picks_t1:
                    self.assertEqual(p.get("weekend_tier"), 1)
                    self.assertGreaterEqual(p["nights"], 3)

                # Brand copy verification: lead-destination minimalist subject, <= 42 chars, zero "בבונוס"
                lead_city_t1 = picks_t1[0]["city_he"]
                self.assertEqual(camp_t1["subject_he"], f"{lead_city_t1} ועוד 2 סופ״שים באירופה")
                self.assertLessEqual(len(camp_t1["subject_he"]), 42)
                self.assertNotIn("בבונוס", camp_t1["subject_he"])
                self.assertNotIn("בבונוס", camp_t1["html_snapshot_he"])
                self.assertIn("סופ״ש קרוב באירופה", camp_t1["html_snapshot_he"])
                self.assertIn("לכל סופי השבוע הפנויים", camp_t1["html_snapshot_he"])

                # Case 2: Only 1 Tier-1 destination (CDG) + Tier-2 (LCA, ATH) -> CDG first, Tier-2 fills slots 2 & 3
                with repo.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability WHERE destination_iata IN ('AMS', 'LHR')")
                res_mix = ns.create_or_refresh_draft(
                    campaign_type="weekend_escape", base_url=BASE_URL, as_of_date=as_of
                )
                picks_mix = json.loads(res_mix["campaign"]["metadata_json"]).get("picks") or []
                self.assertEqual(len(picks_mix), 3)
                self.assertEqual(picks_mix[0]["ui_dest_code"], "PAR")
                self.assertEqual(picks_mix[0].get("weekend_tier"), 1)
                self.assertEqual({p["ui_dest_code"] for p in picks_mix[1:]}, {"LCA", "ATH"})
                self.assertTrue(all(p.get("weekend_tier") == 2 for p in picks_mix[1:]))

                # Case 3: Zero Tier-1 -> clean fallback to Tier-2 (LCA, ATH) with singular n=2 Hebrew grammar
                with repo.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability WHERE destination_iata = 'CDG'")
                res_t2 = ns.create_or_refresh_draft(
                    campaign_type="weekend_escape", base_url=BASE_URL, as_of_date=as_of
                )
                camp_t2 = res_t2["campaign"]
                picks_t2 = json.loads(camp_t2["metadata_json"]).get("picks") or []
                self.assertEqual({p["ui_dest_code"] for p in picks_t2}, {"LCA", "ATH"})
                lead_city_t2 = picks_t2[0]["city_he"]
                self.assertEqual(camp_t2["subject_he"], f"{lead_city_t2} ועוד סופ״ש באירופה")
                self.assertLessEqual(len(camp_t2["subject_he"]), 42)

                # Case 4: holiday_radar uses lead-destination minimalist subject with zero "בבונוס"
                _seed_live_bonus_pair(
                    repo, dest_iata="ATH", dep_date=date(2027, 4, 24), ret_date=date(2027, 4, 29), points=8500, flight_prefix="LY54"
                )
                _seed_live_bonus_pair(
                    repo, dest_iata="VIE", dep_date=date(2027, 4, 24), ret_date=date(2027, 4, 29), points=12000, flight_prefix="LY36"
                )
                res_hol = ns.create_or_refresh_draft(
                    campaign_type="holiday_radar",
                    holiday_code="PESACH",
                    base_url=BASE_URL,
                    as_of_date=date(2027, 2, 15),
                )
                camp_hol = res_hol["campaign"]
                picks_hol = json.loads(camp_hol["metadata_json"]).get("picks") or []
                lead_hol_city = picks_hol[0]["city_he"]
                self.assertEqual(camp_hol["subject_he"], f"פסח: {lead_hol_city} ועוד יעד פנוי")
                self.assertNotIn("בבונוס", camp_hol["subject_he"])
                self.assertNotIn("בבונוס", camp_hol["html_snapshot_he"])
                self.assertLessEqual(len(camp_hol["subject_he"]), 42)

    def test_tuesday_deal_spotlight_prioritizes_aspirational_destinations_over_sofia_and_fallback(self) -> None:
        """Tuesday Deal Spotlight must prefer Tier-1 aspirational destinations (e.g. Paris) over Sofia/Bucharest, with clean fallback and override support."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "tue_tiers.db"
            with _EnvCtx(_base_test_env()):
                cli = VacationPlannerTestClient(db_path=db_path)
                repo = cli.router.repository
                ns = cli.router.newsletter_service
                as_of = date(2027, 1, 5)  # Tuesday

                with repo.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability")

                # Seed SOF (cheap short-haul -> high raw score) AND CDG (Paris -> Tier-1 aspirational)
                _seed_live_bonus_pair(
                    repo, dest_iata="SOF", dep_date=date(2027, 2, 4), ret_date=date(2027, 2, 8), points=8000, flight_prefix="LY55"
                )
                _seed_live_bonus_pair(
                    repo, dest_iata="CDG", dep_date=date(2027, 2, 4), ret_date=date(2027, 2, 9), points=15600, flight_prefix="LY32"
                )
                deal_override = {
                    "deal_date": "2027-01-05",
                    "discount_pct": 50,
                    "periods": [
                        {
                            "start_date": "2027-02-01",
                            "end_date": "2027-02-28",
                            "economy_destinations": [
                                {"search_code": "SOF", "airport_iatas": ["SOF"], "city_he": "סופיה", "city_en": "Sofia"},
                                {"search_code": "PAR", "airport_iatas": ["CDG"], "city_he": "פריז", "city_en": "Paris"},
                            ],
                            "premium_destinations": [],
                            "business_destinations": [],
                        }
                    ],
                }

                # 1. Auto-selection: Paris (Tier 1) MUST beat Sofia (Tier 2)
                res_auto = ns.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=as_of,
                    deal_override=deal_override,
                )
                meta_auto = json.loads(res_auto["campaign"]["metadata_json"])
                self.assertIsNotNone(meta_auto.get("spotlight"))
                self.assertEqual(meta_auto["spotlight"]["ui_dest_code"], "PAR")
                self.assertEqual(meta_auto["spotlight"]["spotlight_tier"], 1)
                self.assertIn("פריז", res_auto["campaign"]["subject_he"])
                # Boarding Pass dates include Hebrew & English day-of-week (2027-02-04 Thu -> 2027-02-09 Tue)
                self.assertIn("ה׳, 4 בפבר׳ 2027", res_auto["campaign"]["html_snapshot_he"])
                self.assertIn("ג׳, 9 בפבר׳ 2027", res_auto["campaign"]["html_snapshot_he"])
                self.assertIn("Thu, Feb 4, 2027", res_auto["campaign"]["html_snapshot_en"])
                self.assertIn("Tue, Feb 9, 2027", res_auto["campaign"]["html_snapshot_en"])
                # Tier-1 candidates sorted first in override dropdown
                self.assertEqual(res_auto["candidates"][0]["code"], "PAR")

                # 2. Explicit admin override to SOF still works
                res_ov = ns.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=as_of,
                    override_dest="SOF",
                    deal_override=deal_override,
                )
                meta_ov = json.loads(res_ov["campaign"]["metadata_json"])
                self.assertEqual(meta_ov["spotlight"]["ui_dest_code"], "SOF")

                # 3. Fallback: when CDG has no seats, seamlessly falls back to SOF (Tier 2)
                with repo.connection() as conn:
                    conn.execute("DELETE FROM elal_bonus_availability WHERE destination_iata = 'CDG'")
                res_fb = ns.create_or_refresh_draft(
                    campaign_type="tuesday_deal",
                    base_url=BASE_URL,
                    as_of_date=as_of,
                    deal_override=deal_override,
                )
                meta_fb = json.loads(res_fb["campaign"]["metadata_json"])
                self.assertEqual(meta_fb["spotlight"]["ui_dest_code"], "SOF")
                self.assertEqual(meta_fb["spotlight"]["spotlight_tier"], 2)


if __name__ == "__main__":
    unittest.main()

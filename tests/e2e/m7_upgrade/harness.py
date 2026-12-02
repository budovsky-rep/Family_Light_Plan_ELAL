"""Zero-dependency E2E harness for `tests/e2e/m7_upgrade/`.

Provides:
- `EnvGuard`: safe save/restore of `os.environ` keys.
- `M7TestEnv`: isolated temporary SQLite DB, multi-user client factory (fast
  `test-login` + OAuth 2.0 PKCE `token_exchanger`), CSRF/admin/notification
  setup, `#live` sync & reconcile helpers, search helpers, and an on-demand
  local `ThreadingHTTPServer`.
- `ChromeCDPSession`: zero-dependency Python 3.13 stdlib RFC 6455 WebSocket
  Chrome DevTools Protocol (CDP) driver for `/usr/bin/google-chrome` with
  Chrome 158 keyring-deadlock avoidance (`--password-store=basic`,
  `--use-mock-keychain`), short `--user-data-dir`, Google Fonts blocking,
  Service Worker stub, real mouse/keyboard input, `elementFromPoint` z-index
  checks, console/page JS error capture, and optional PNG screenshots via
  `FVP_E2E_SCREENSHOT_DIR`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import gc
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Iterable, Optional
import urllib.parse
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.auth_service import (  # noqa: E402
    build_unsigned_or_hs256_jwt_for_test,
    pkce_s256_challenge,
    sha256_hex,
)
from backend.app.main import (  # noqa: E402
    TestResponse,
    VacationPlannerTestClient,
    create_http_server,
)

# ---------------------------------------------------------------------------
# Verified Deterministic 2027 Calendar Dates (Mon->Mon, Pesach, Shabbat, YK)
# ---------------------------------------------------------------------------
CLEAN_DEP = "2027-05-03"  # Mon, non-holiday, non-Shabbat, non-Yom Kippur
CLEAN_RET = "2027-05-10"  # Mon (7 nights)
CLEAN_DEP_2 = "2027-05-17"  # Mon
CLEAN_RET_2 = "2027-05-24"  # Mon (7 nights)
PESACH_DEP = "2027-04-21"  # Wed inside Pesach 2027
PESACH_RET = "2027-04-28"  # Wed (7 nights)
SUKKOT_DEP = "2027-10-17"  # Sun inside Sukkot 2027
SUKKOT_RET = "2027-10-21"  # Thu (4 nights)
SHABBAT_FRI = "2027-05-07"  # Friday
SHABBAT_SAT = "2027-05-08"  # Saturday
YK_EVE = "2027-10-10"  # Yom Kippur Eve 2027 (Sun)
YK_DAY = "2027-10-11"  # Yom Kippur Day 2027 (Mon)

# Canonical flight defaults per IATA from DESTINATION_CATALOG
_CANONICAL_FLIGHTS: dict[str, dict[str, tuple[str, str, str]]] = {
    "FCO": {"OUTBOUND": ("LY381", "07:15", "10:00"), "INBOUND": ("LY384", "21:45", "02:10")},
    "MXP": {"OUTBOUND": ("LY387", "07:50", "10:55"), "INBOUND": ("LY388", "12:15", "17:05")},
    "ATH": {"OUTBOUND": ("LY541", "08:00", "10:15"), "INBOUND": ("LY544", "20:30", "22:35")},
    "LHR": {"OUTBOUND": ("LY315", "09:05", "12:35"), "INBOUND": ("LY316", "14:50", "21:45")},
    "LTN": {"OUTBOUND": ("LY311", "06:15", "09:50"), "INBOUND": ("LY312", "11:05", "18:00")},
    "CDG": {"OUTBOUND": ("LY323", "09:00", "13:05"), "INBOUND": ("LY324", "15:10", "20:35")},
    "JFK": {"OUTBOUND": ("LY001", "00:45", "05:50"), "INBOUND": ("LY002", "13:30", "07:05")},
    "EWR": {"OUTBOUND": ("LY027", "12:30", "17:45"), "INBOUND": ("LY028", "21:00", "14:30")},
    "RHO": {"OUTBOUND": ("LY5121", "09:10", "10:45"), "INBOUND": ("LY5122", "19:40", "21:10")},
    "PFO": {"OUTBOUND": ("LY5131", "08:20", "09:30"), "INBOUND": ("LY5132", "20:00", "21:05")},
    "LIS": {"OUTBOUND": ("LY375", "07:10", "11:15"), "INBOUND": ("LY376", "12:45", "20:00")},
    "MAD": {"OUTBOUND": ("LY395", "07:00", "11:20"), "INBOUND": ("LY396", "12:55", "18:45")},
    "BCN": {"OUTBOUND": ("LY393", "06:45", "10:30"), "INBOUND": ("LY394", "12:00", "17:15")},
    "VIE": {"OUTBOUND": ("LY361", "06:30", "09:20"), "INBOUND": ("LY362", "10:40", "15:15")},
    "PRG": {"OUTBOUND": ("LY2521", "07:00", "10:05"), "INBOUND": ("LY2522", "11:30", "16:20")},
    "BUD": {"OUTBOUND": ("LY2365", "07:30", "10:00"), "INBOUND": ("LY2366", "11:20", "15:35")},
    "AMS": {"OUTBOUND": ("LY337", "06:00", "10:05"), "INBOUND": ("LY338", "11:45", "17:15")},
    "ZRH": {"OUTBOUND": ("LY347", "06:45", "10:05"), "INBOUND": ("LY348", "11:30", "16:20")},
    "BKK": {"OUTBOUND": ("LY081", "22:30", "13:55"), "INBOUND": ("LY082", "23:55", "06:45")},
}


# ---------------------------------------------------------------------------
# Field-Alias Helpers (M4 Contract Resilience per PROJECT.md §4)
# ---------------------------------------------------------------------------
def alert_name(alert: dict[str, Any]) -> str:
    return str(alert.get("name") or alert.get("alert_name") or "")


def alert_status(alert: dict[str, Any]) -> str:
    return str(alert.get("status") or "").upper()


def alert_cabins(alert: dict[str, Any]) -> list[str]:
    val = alert.get("cabins")
    if val is None:
        val = alert.get("preferred_cabins")
    return list(val or [])


def alert_min_seats(alert: dict[str, Any]) -> int:
    val = alert.get("min_seats_required")
    if val is None:
        val = alert.get("required_seats")
    return int(val or 0)


def is_matched_status(status: str) -> bool:
    return str(status or "").upper() in {"MATCHED", "TRIGGERED"}


def unwrap_alert(payload: dict[str, Any]) -> dict[str, Any]:
    if isinstance(payload.get("alert"), dict):
        return payload["alert"]
    return payload


def unwrap_favorite(payload: dict[str, Any]) -> dict[str, Any]:
    if isinstance(payload.get("item"), dict):
        return payload["item"]
    if isinstance(payload.get("favorite"), dict):
        return payload["favorite"]
    return payload


# ---------------------------------------------------------------------------
# Environment Variable Guard
# ---------------------------------------------------------------------------
class EnvGuard:
    """Context manager saving and restoring `os.environ` keys cleanly."""

    def __init__(self, overrides: dict[str, Optional[str]]) -> None:
        self._overrides = dict(overrides)
        self._saved: dict[str, Optional[str]] = {}
        self._active = False

    def __enter__(self) -> "EnvGuard":
        for key, val in self._overrides.items():
            self._saved[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(val)
        self._active = True
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.restore()

    def restore(self) -> None:
        if not self._active:
            return
        for key, prev in self._saved.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev
        self._active = False


# ---------------------------------------------------------------------------
# Isolated Multi-User Test Environment & Live HTTP Server Factory
# ---------------------------------------------------------------------------
class M7TestEnv:
    """Isolated temp SQLite DB + multi-user client factory + sync builders + optional live HTTP server."""

    def __init__(
        self,
        *,
        admin_email: str = "admin.m7@gmail.com",
        smtp_test_mode: bool = True,
        live_fetch_enabled: bool = False,
        env_overrides: Optional[dict[str, Optional[str]]] = None,
    ) -> None:
        self.admin_email = admin_email
        self._tmpdir = Path(tempfile.mkdtemp(prefix="fvp_m7_env_"))
        self.db_path = self._tmpdir / "m7_test.db"
        self._clients: list[VacationPlannerTestClient] = []
        self._server: Any = None
        self._server_thread: Optional[threading.Thread] = None
        self._base_url: Optional[str] = None
        self._port: Optional[int] = None

        base_env: dict[str, Optional[str]] = {
            "ELAL_LIVE_FETCH_ENABLED": "1" if live_fetch_enabled else "0",
            "ELAL_ALLOW_DIRECT_HTTP_EGRESS": "0",
            "VACATION_PLANNER_AUTH_TEST_MODE": "1",
            "VACATION_PLANNER_ADMIN_EMAILS": admin_email,
            "SMTP_TEST_MODE": "1" if smtp_test_mode else "0",
            "PUBLIC_BASE_URL": None,
            "SMTP_HOST": None,
            "SMTP_PORT": None,
            "SMTP_USERNAME": None,
            "SMTP_PASSWORD": None,
            "SMTP_FROM_EMAIL": None,
            "VACATION_PLANNER_DB_PATH": None,
        }
        if env_overrides:
            base_env.update(env_overrides)
        self._env_guard = EnvGuard(base_env)
        self._env_guard.__enter__()

    def __enter__(self) -> "M7TestEnv":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._server is not None:
            try:
                worker = getattr(self._server.router, "alert_worker", None)
                if worker is not None and hasattr(worker, "stop"):
                    worker.stop()
            except Exception:
                pass
            try:
                self._server.shutdown()
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass
            if self._server_thread is not None:
                try:
                    self._server_thread.join(timeout=3.0)
                except Exception:
                    pass
            try:
                self._server.router.repository.close()
            except Exception:
                pass
            self._server = None
            self._server_thread = None

        for cli in self._clients:
            try:
                cli.router.repository.close()
            except Exception:
                pass
        self._clients.clear()

        self._env_guard.restore()
        for _ in range(5):
            if not self._tmpdir.exists():
                break
            try:
                shutil.rmtree(self._tmpdir)
                break
            except OSError:
                gc.collect()
                time.sleep(0.1)
        if self._tmpdir.exists():
            shutil.rmtree(self._tmpdir, ignore_errors=True)

    # ---- Clients & Authentication -----------------------------------------
    def make_guest_client(self) -> VacationPlannerTestClient:
        cli = VacationPlannerTestClient(db_path=self.db_path)
        cli.default_headers["User-Agent"] = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )
        self._clients.append(cli)
        return cli

    def _login_via_oauth(
        self,
        client: VacationPlannerTestClient,
        email: str,
        display_name: str,
    ) -> dict[str, Any]:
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
            assert code == "m7-test-oauth-code"
            assert code_verifier == captured_verifiers[-1]
            assert redirect_uri.endswith("/api/v1/auth/google/callback")
            now_ep = int(time.time())
            sub_val = f"google-sub-{sha256_hex(email.lower())[:24]}"
            id_tok = build_unsigned_or_hs256_jwt_for_test(
                {
                    "iss": "https://accounts.google.com",
                    "aud": client_id,
                    "sub": sub_val,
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
                "access_token": "ephemeral-access-tok",
                "refresh_token": "ephemeral-refresh-tok",
            }

        client.router.auth_service.token_exchanger = _exchanger
        repo.create_oauth_login_state = _spy_create_state  # type: ignore[method-assign]
        try:
            with EnvGuard(
                {
                    "GOOGLE_OAUTH_CLIENT_ID": "m7-test-client.apps.googleusercontent.com",
                    "GOOGLE_OAUTH_CLIENT_SECRET": "m7-test-secret",
                    "VACATION_PLANNER_AUTH_TEST_MODE": None,
                }
            ):
                login_resp = client.get("/api/v1/auth/google/login")
                assert login_resp.status_code == 302, f"OAuth login failed: {login_resp.status_code} {login_resp.text}"
                loc = login_resp.headers["Location"]
                q_map = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(loc).query))
                assert q_map["code_challenge"] == pkce_s256_challenge(captured_verifiers[-1])
                cb_resp = client.get(
                    f"/api/v1/auth/google/callback?code=m7-test-oauth-code&state={urllib.parse.quote(q_map['state'])}"
                )
                assert cb_resp.status_code == 302, f"OAuth callback failed: {cb_resp.status_code} {cb_resp.text}"
                sess_resp = client.get("/api/v1/auth/session")
                assert sess_resp.status_code == 200, sess_resp.text
                sess = sess_resp.json()
                assert sess.get("authenticated") is True, sess
                return sess
        finally:
            repo.create_oauth_login_state = orig_create  # type: ignore[method-assign]

    def make_user_client(
        self,
        email: str = "alice.m7@gmail.com",
        *,
        display_name: str = "",
        notifications_enabled: bool = False,
        profile: Optional[dict[str, Any]] = None,
        use_oauth: bool = False,
    ) -> tuple[VacationPlannerTestClient, dict[str, Any]]:
        cli = self.make_guest_client()
        live_flag = os.environ.get("ELAL_LIVE_FETCH_ENABLED", "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if use_oauth or live_flag:
            sess = self._login_via_oauth(cli, email=email, display_name=display_name or email.split("@")[0])
        else:
            resp = cli.post(
                "/api/v1/auth/test-login",
                json={"email": email, "display_name": display_name or email.split("@")[0]},
            )
            assert resp.status_code == 200, f"test-login failed: {resp.status_code} {resp.text}"
            sess_resp = cli.get("/api/v1/auth/session")
            assert sess_resp.status_code == 200, sess_resp.text
            sess = sess_resp.json()
            assert sess.get("authenticated") is True, sess

        csrf = str(sess.get("csrf_token") or "")
        assert csrf, "Missing csrf_token in session"
        cli.default_headers["X-CSRF-Token"] = csrf

        if notifications_enabled:
            n_resp = cli.put(
                "/api/v1/auth/notifications",
                json={
                    "notifications_enabled": True,
                    "notification_preferences": {
                        "award_seat_alerts": True,
                        "holiday_reminders": True,
                        "preferred_locale": "he",
                    },
                },
            )
            assert n_resp.status_code == 200, f"enable notifications failed: {n_resp.status_code} {n_resp.text}"

        if profile is not None:
            p_resp = cli.put("/api/v1/profile", json=profile)
            assert p_resp.status_code == 200, f"save profile failed: {p_resp.status_code} {p_resp.text}"

        sess_final = cli.get("/api/v1/auth/session").json()
        return cli, sess_final

    def make_admin_client(
        self,
        *,
        notifications_enabled: bool = False,
        use_oauth: bool = False,
    ) -> tuple[VacationPlannerTestClient, dict[str, Any]]:
        cli, sess = self.make_user_client(
            email=self.admin_email,
            display_name="M7 Admin",
            notifications_enabled=notifications_enabled,
            use_oauth=use_oauth,
        )
        assert sess.get("is_admin") is True, f"Admin email {self.admin_email} not recognized as admin: {sess}"
        return cli, sess

    @staticmethod
    def csrf_headers(session: dict[str, Any]) -> dict[str, str]:
        return {"X-CSRF-Token": str(session.get("csrf_token") or "")}

    # ---- Inventory & Sync Helpers -----------------------------------------
    def clear_non_live_bonus_rows(self) -> int:
        """Delete pre-seeded non-#live rows & proposal caches so `#live` syncs & reconciles are deterministic."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute(
                "DELETE FROM elal_bonus_availability WHERE COALESCE(source_url, '') NOT LIKE '%#live%'"
            )
            deleted = cur.rowcount
            conn.execute("DELETE FROM vacation_option_proposals")
            conn.execute("DELETE FROM flight_itineraries")
            conn.commit()
            return int(deleted)
        finally:
            conn.close()

    def clear_all_bonus_rows(self) -> int:
        """Delete all bonus availability rows & cached itineraries/proposals."""
        conn = sqlite3.connect(str(self.db_path))
        try:
            cur = conn.execute("DELETE FROM elal_bonus_availability")
            deleted = cur.rowcount
            conn.execute("DELETE FROM vacation_option_proposals")
            conn.execute("DELETE FROM flight_itineraries")
            conn.commit()
            return int(deleted)
        finally:
            conn.close()

    def _sync_client(self, client: Optional[VacationPlannerTestClient]) -> VacationPlannerTestClient:
        if client is not None:
            return client
        if self._clients:
            return self._clients[0]
        return self.make_guest_client()

    @staticmethod
    def flight_row(
        dest: str,
        flight_date: str,
        direction: str = "OUTBOUND",
        *,
        flight_number: Optional[str] = None,
        economy_seats: int | str = "2+",
        premium_seats: int | str = 0,
        business_seats: int | str = 0,
        dep_time: Optional[str] = None,
        arr_time: Optional[str] = None,
    ) -> dict[str, Any]:
        dest_u = dest.upper()
        dir_u = direction.upper()
        defaults = _CANONICAL_FLIGHTS.get(dest_u, {}).get(dir_u, ("LY381", "08:00", "11:00"))
        return {
            "destination_iata": dest_u,
            "direction": dir_u,
            "flight_date": flight_date,
            "flight_number": flight_number or defaults[0],
            "departure_time_local": dep_time or defaults[1],
            "arrival_time_local": arr_time or defaults[2],
            "economy_seats": economy_seats,
            "premium_seats": premium_seats,
            "business_seats": business_seats,
        }

    @staticmethod
    def accumulated_output_payload(records: list[dict[str, Any]]) -> dict[str, Any]:
        return {"AccumulatedOutput": {"resultSet": [{"Record": records}]}}

    def sync_flights(
        self,
        flights: list[dict[str, Any]],
        *,
        destinations: Optional[list[str]] = None,
        start_date: str = "2027-04-01",
        end_date: str = "2027-05-31",
        reconcile_slices: Optional[list[dict[str, Any]]] = None,
        client: Optional[VacationPlannerTestClient] = None,
    ) -> TestResponse:
        inferred_dests = destinations or sorted(
            {str(f.get("destination_iata", "")).upper() for f in flights if f.get("destination_iata")}
        )
        body: dict[str, Any] = {
            "origin": "TLV",
            "destinations": inferred_dests or ["FCO"],
            "start_date": start_date,
            "end_date": end_date,
            "force_refresh": True,
            "rbd_payload": flights,
        }
        if reconcile_slices is not None:
            body["reconcile_slices"] = reconcile_slices
        return self._sync_client(client).post("/api/v1/elal-bonus/sync", json=body)

    def reconcile_empty(
        self,
        destinations: list[str],
        start_date: str = "2027-04-01",
        end_date: str = "2027-05-31",
        cabins: Iterable[str] = ("E", "A", "I"),
        *,
        client: Optional[VacationPlannerTestClient] = None,
    ) -> TestResponse:
        dests = [d.upper() for d in destinations]
        body: dict[str, Any] = {
            "origin": "TLV",
            "destinations": dests,
            "start_date": start_date,
            "end_date": end_date,
            "reconcile_slices": [
                {
                    "destinations": dests,
                    "start_date": start_date,
                    "end_date": end_date,
                    "cabins": list(cabins),
                }
            ],
        }
        return self._sync_client(client).post("/api/v1/elal-bonus/sync", json=body)

    def sync_roundtrip(
        self,
        dest: str = "FCO",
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
        client: Optional[VacationPlannerTestClient] = None,
    ) -> TestResponse:
        dest_u = dest.upper()
        reconcile_slices = None
        if reconcile_first:
            reconcile_slices = [
                {
                    "destinations": [dest_u],
                    "start_date": dep_date,
                    "end_date": ret_date,
                    "cabins": ["E", "A", "I"],
                }
            ]
        flights = [
            self.flight_row(
                dest_u,
                dep_date,
                "OUTBOUND",
                economy_seats=out_econ,
                premium_seats=out_prem,
                business_seats=out_biz,
            ),
            self.flight_row(
                dest_u,
                ret_date,
                "INBOUND",
                economy_seats=in_econ,
                premium_seats=in_prem,
                business_seats=in_biz,
            ),
        ]
        return self.sync_flights(
            flights,
            destinations=[dest_u],
            start_date=dep_date,
            end_date=ret_date,
            reconcile_slices=reconcile_slices,
            client=client,
        )

    # ---- Search & Share Payload Helpers -----------------------------------
    @staticmethod
    def search_explicit(
        client: VacationPlannerTestClient,
        destinations: list[str],
        dep_date: str = CLEAN_DEP,
        ret_date: str = CLEAN_RET,
        *,
        flex_days: int = 0,
        include_open_jaw: bool = False,
        airline_mode: str = "EL_AL_ONLY",
        extra: Optional[dict[str, Any]] = None,
    ) -> TestResponse:
        body: dict[str, Any] = {
            "date_selection_mode": "SPECIFIC_DATES",
            "airline_selection_mode": airline_mode,
            "destination_iatas": [d.upper() for d in destinations],
            "specific_departure_date": dep_date,
            "specific_return_date": ret_date,
            "flex_days_plus_minus": flex_days,
            "include_open_jaw": include_open_jaw,
        }
        if extra:
            body.update(extra)
        return client.post("/api/v1/vacations/search", json=body)

    @staticmethod
    def search_holiday(
        client: VacationPlannerTestClient,
        destinations: list[str],
        holiday_code: str = "PESACH",
        target_year: int = 2027,
        *,
        min_nights: int = 4,
        max_nights: int = 8,
        extra: Optional[dict[str, Any]] = None,
    ) -> TestResponse:
        body: dict[str, Any] = {
            "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
            "airline_selection_mode": "EL_AL_ONLY",
            "destination_iatas": [d.upper() for d in destinations],
            "direct_holiday_code": holiday_code,
            "direct_target_year": target_year,
            "min_trip_nights": min_nights,
            "max_trip_nights": max_nights,
        }
        if extra:
            body.update(extra)
        return client.post("/api/v1/vacations/search", json=body)

    @staticmethod
    def make_share_plan_payload(
        proposal: Optional[dict[str, Any]] = None,
        *,
        recipients: Optional[list[str]] = None,
        locale: str = "he",
        personal_note: str = "שיתוף הצעת חופשה לבדיקה",
    ) -> dict[str, Any]:
        if proposal is not None:
            itin = proposal.get("itinerary") or {}
            dest_name = proposal.get("destination_name_he") or itin.get("destination_iata") or "רומא"
            plan = {
                "destination_name": str(dest_name),
                "origin_iata": str(itin.get("origin_iata") or "TLV"),
                "destination_iata": str(itin.get("destination_iata") or "FCO"),
                "departure_date": str(itin.get("departure_date") or CLEAN_DEP),
                "return_date": str(itin.get("return_date") or CLEAN_RET),
                "trip_nights": int(itin.get("trip_nights") or 7),
                "outbound_flight": f"LY381 · {itin.get('departure_date') or CLEAN_DEP} 07:15→10:00",
                "return_flight": f"LY384 · {itin.get('return_date') or CLEAN_RET} 21:45→02:10",
                "bonus_summary": str(itin.get("bonus_direction_coverage") or "BOTH_DIRECTIONS"),
                "booking_url": str(itin.get("booking_deep_link_url") or "https://www.elal.com/heb/israel"),
            }
        else:
            plan = {
                "destination_name": "רומא",
                "origin_iata": "TLV",
                "destination_iata": "FCO",
                "departure_date": CLEAN_DEP,
                "return_date": CLEAN_RET,
                "trip_nights": 7,
                "outbound_flight": f"LY381 · {CLEAN_DEP} 07:15→10:00",
                "return_flight": f"LY384 · {CLEAN_RET} 21:45→02:10",
                "bonus_summary": "בונוס דו-כיווני",
                "booking_url": "https://www.elal.com/heb/israel",
            }
        payload: dict[str, Any] = {
            "locale": locale,
            "personal_note": personal_note,
            "plan": plan,
        }
        if recipients is not None:
            payload["recipients"] = recipients
        return payload

    # ---- Live HTTP Server (for Tier 4 Real Browser Tests) -----------------
    def start_live_server(self) -> tuple[str, int]:
        if self._server is not None and self._base_url and self._port:
            return self._base_url, self._port
        srv = create_http_server(host="127.0.0.1", port=0, db_path=self.db_path)
        port = int(srv.server_address[1])
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        self._server = srv
        self._server_thread = thread
        self._port = port
        self._base_url = f"http://127.0.0.1:{port}"
        # Wait briefly for health endpoint to respond
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.time() + 5.0
        while time.time() < deadline:
            try:
                with opener.open(f"{self._base_url}/api/v1/health", timeout=1.0) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.05)
        return self._base_url, port

    def http_post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        headers: Optional[dict[str, str]] = None,
    ) -> tuple[int, str]:
        """Make a real HTTP POST to the running live server (proxy-bypassed)."""
        assert self._base_url, "Call start_live_server() first"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers = {"Content-Type": "application/json; charset=utf-8"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(f"{self._base_url}{path}", data=data, headers=req_headers, method="POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=15.0) as resp:
                return int(resp.status), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return int(err.code), err.read().decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Zero-Dependency Headless Chrome CDP Driver (Chrome 158 Verified)
# ---------------------------------------------------------------------------
_CDP_PRELOAD_JS = r"""
(() => {
  window.__fvpJsErrors = window.__fvpJsErrors || [];
  const pushErr = (prefix, msg) => {
    const s = String(msg || '');
    if (s.includes('fonts.googleapis.com') || s.includes('fonts.gstatic.com')) return;
    window.__fvpJsErrors.push(prefix + ': ' + s);
  };
  window.addEventListener('error', (ev) => {
    pushErr('error', (ev && ev.message) || (ev && ev.error && ev.error.stack) || String(ev));
  });
  window.addEventListener('unhandledrejection', (ev) => {
    const r = ev && ev.reason;
    pushErr('unhandledrejection', (r && (r.stack || r.message)) || String(r));
  });
  const origConsoleError = console.error ? console.error.bind(console) : null;
  if (origConsoleError) {
    console.error = (...args) => {
      try {
        pushErr('console.error', args.map((a) => (a && a.message) ? a.message : String(a)).join(' '));
      } catch (_) {}
      return origConsoleError(...args);
    };
  }
  try {
    if (navigator.serviceWorker) {
      navigator.serviceWorker.register = () => Promise.resolve({
        scope: '/',
        unregister: () => Promise.resolve(true),
        update: () => Promise.resolve(),
      });
    }
  } catch (_) {}
})();
"""

_CDP_HELPER_LIB_JS = r"""
(() => {
  const H = {
    vis(target) {
      const el = typeof target === 'string' ? document.querySelector(target) : target;
      if (!el || !el.isConnected) return false;
      if (typeof el.checkVisibility === 'function') {
        if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
      } else {
        const cs = window.getComputedStyle(el);
        if (!cs || cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) <= 0) return false;
      }
      const r = el.getBoundingClientRect();
      return r.width > 1 && r.height > 1;
    },
    rect(target) {
      const el = typeof target === 'string' ? document.querySelector(target) : target;
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return {
        x: r.left,
        y: r.top,
        w: r.width,
        h: r.height,
        right: r.right,
        bottom: r.bottom,
        visible: H.vis(el),
      };
    },
    describe(el) {
      if (!el) return 'nothing';
      const cls = typeof el.className === 'string' && el.className.trim()
        ? '.' + el.className.trim().split(/\s+/).join('.')
        : '';
      return el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + cls;
    },
    clickPointForEl(el, label) {
      if (!el) return { err: 'no element found for ' + label };
      el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'nearest' });
      if (!H.vis(el)) return { err: label + ' is not visible' };
      const r = el.getBoundingClientRect();
      const x = r.left + r.width / 2;
      const y = r.top + r.height / 2;
      const hit = document.elementFromPoint(x, y);
      if (!hit || !(hit === el || el.contains(hit) || hit.contains(el))) {
        return { err: label + ' is occluded at centre by ' + H.describe(hit) };
      }
      return { x, y };
    },
    clickPoint(sel) {
      return H.clickPointForEl(document.querySelector(sel), sel);
    },
    elementAtCenterIsInside(sel) {
      const el = document.querySelector(sel);
      if (!el || !H.vis(el)) return { ok: false, desc: 'not-visible:' + sel };
      el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'nearest' });
      const r = el.getBoundingClientRect();
      const cx = Math.max(1, Math.min(window.innerWidth - 1, r.left + r.width / 2));
      const cy = Math.max(1, Math.min(window.innerHeight - 1, r.top + r.height / 2));
      const hit = document.elementFromPoint(cx, cy);
      const inside = Boolean(hit && (hit === el || el.contains(hit)));
      return { ok: inside, desc: H.describe(hit), x: cx, y: cy };
    }
  };
  window.__fvpTest = H;
  return true;
})()
"""


class ChromeCDPSession:
    """Zero-dependency stdlib RFC 6455 WebSocket CDP client for `/usr/bin/google-chrome`."""

    CHROME_BIN = Path("/usr/bin/google-chrome")
    _KEYS = {
        "Escape": ("Escape", 27),
        "Tab": ("Tab", 9),
        "Enter": ("Enter", 13),
        "Backspace": ("Backspace", 8),
        "a": ("KeyA", 65),
    }
    MOD_CTRL = 2
    MOD_SHIFT = 8
    # Extra Chrome command-line switches for subclasses. Headless Chrome on a machine with no mouse answers
    # `(hover: none)` / `(pointer: none)`, so a session that has to render the hover-desktop CSS sets
    # HOVER_DESKTOP_CHROME_ARGS here.
    EXTRA_CHROME_ARGS: tuple[str, ...] = ()
    HOVER_DESKTOP_CHROME_ARGS: tuple[str, ...] = (
        "--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4",
    )

    def __init__(self, *, width: int = 1440, height: int = 900) -> None:
        if not self.CHROME_BIN.exists():
            raise RuntimeError(f"Headless Chrome binary not found at {self.CHROME_BIN}")

        self._msg_id = 0
        self._cdp_errors: list[str] = []
        self._sock: Optional[socket.socket] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._leftover = bytearray()
        self._closed = False

        # Linux AF_UNIX SingletonSocket path must stay < 108 bytes (both --user-data-dir and child TMPDIR).
        use_short_tmp = os.path.isdir("/tmp") and (
            len(tempfile.gettempdir()) > 55 or len(os.environ.get("TMPDIR", "")) > 55
        )
        short_parent = "/tmp" if use_short_tmp else None
        self._user_data_dir = tempfile.mkdtemp(prefix="fvp_cdp_", dir=short_parent)
        if len(self._user_data_dir) > 80 and os.path.isdir("/tmp"):
            shutil.rmtree(self._user_data_dir, ignore_errors=True)
            self._user_data_dir = tempfile.mkdtemp(prefix="fvp_cdp_", dir="/tmp")
            use_short_tmp = True
        chrome_env: Optional[dict[str, str]] = None
        if use_short_tmp:
            chrome_env = os.environ.copy()
            chrome_env["TMPDIR"] = "/tmp"

        try:
            self._proc = subprocess.Popen(
                [
                    str(self.CHROME_BIN),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-extensions",
                    "--password-store=basic",
                    "--use-mock-keychain",
                    "--proxy-server=direct://",
                    "--proxy-bypass-list=*",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={self._user_data_dir}",
                    *self.EXTRA_CHROME_ARGS,
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=chrome_env,
                start_new_session=True,
            )

            port_file = Path(self._user_data_dir) / "DevToolsActivePort"
            deadline = time.time() + 15.0
            while time.time() < deadline:
                if port_file.exists():
                    lines = port_file.read_text("utf-8", errors="replace").splitlines()
                    if lines and lines[0].strip().isdigit():
                        break
                time.sleep(0.05)
            if not port_file.exists():
                raise RuntimeError("Headless Chrome DevToolsActivePort did not appear within 15s")
            cdp_port = int(port_file.read_text("utf-8").splitlines()[0].strip())

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            targets: list[dict[str, Any]] = []
            deadline = time.time() + 10.0
            while time.time() < deadline:
                try:
                    with opener.open(f"http://127.0.0.1:{cdp_port}/json/list", timeout=3.0) as resp:
                        targets = json.loads(resp.read().decode("utf-8"))
                    if any(t.get("type") == "page" and t.get("webSocketDebuggerUrl") for t in targets):
                        break
                except Exception:
                    time.sleep(0.05)
            page_target = next(t for t in targets if t.get("type") == "page")
            ws_path = urllib.parse.urlsplit(page_target["webSocketDebuggerUrl"]).path

            self._sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=25.0)
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            handshake = (
                f"GET {ws_path} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{cdp_port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
            self._sock.sendall(handshake)

            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = self._sock.recv(4096)
                if not chunk:
                    raise RuntimeError("CDP WebSocket handshake closed unexpectedly")
                buf += chunk
            hdr_end = buf.index(b"\r\n\r\n") + 4
            if b"101" not in buf[:hdr_end].split(b"\r\n", 1)[0]:
                raise RuntimeError(f"CDP WebSocket upgrade failed: {buf[:hdr_end]!r}")
            self._leftover = bytearray(buf[hdr_end:])

            self.call("Page.enable")
            self.call("Runtime.enable")
            self.call("Network.enable")
            self.call("Log.enable")
            self.call(
                "Network.setBlockedURLs",
                {"urls": ["*fonts.googleapis.com*", "*fonts.gstatic.com*"]},
            )
            self.call(
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": _CDP_PRELOAD_JS + "\n" + _CDP_HELPER_LIB_JS},
            )
            self.set_viewport(width, height, mobile=False)
        except Exception:
            self.close()
            raise

    def __enter__(self) -> "ChromeCDPSession":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        if self._proc is not None:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            try:
                self._proc.wait(timeout=3.0)
            except Exception:
                pass
            self._proc = None
        shutil.rmtree(self._user_data_dir, ignore_errors=True)

    # ---- WebSocket Transport ----------------------------------------------
    def _ws_send(self, obj: dict[str, Any]) -> None:
        assert self._sock is not None, "CDP socket closed"
        raw_b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        mask = os.urandom(4)
        ln = len(raw_b)
        if ln < 126:
            hdr = bytes([0x81, 0x80 | ln]) + mask
        elif ln < 65536:
            hdr = bytes([0x81, 0x80 | 126]) + struct.pack("!H", ln) + mask
        else:
            hdr = bytes([0x81, 0x80 | 127]) + struct.pack("!Q", ln) + mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(raw_b))
        self._sock.sendall(hdr + masked)

    def _ws_recv_exact(self, n: int) -> bytes:
        assert self._sock is not None, "CDP socket closed"
        while len(self._leftover) < n:
            more = self._sock.recv(65536)
            if not more:
                raise EOFError("CDP WebSocket closed unexpectedly")
            self._leftover.extend(more)
        out = bytes(self._leftover[:n])
        del self._leftover[:n]
        return out

    def _ws_recv_msg(self) -> dict[str, Any]:
        fragments: list[bytes] = []
        while True:
            b0, b1 = self._ws_recv_exact(2)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._ws_recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._ws_recv_exact(8))[0]
            mkey = self._ws_recv_exact(4) if masked else b""
            payload = self._ws_recv_exact(ln)
            if masked:
                payload = bytes(b ^ mkey[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # PING -> PONG
                assert self._sock is not None
                mask_p = os.urandom(4)
                self._sock.sendall(
                    bytes([0x8A, 0x80 | len(payload)])
                    + mask_p
                    + bytes(b ^ mask_p[i % 4] for i, b in enumerate(payload))
                )
                continue
            if opcode == 0x8:  # CLOSE
                raise EOFError("CDP WebSocket received CLOSE frame")
            fragments.append(payload)
            if fin:
                return json.loads(b"".join(fragments).decode("utf-8"))

    def _handle_event(self, ev: dict[str, Any]) -> None:
        method = ev.get("method")
        params = ev.get("params") or {}
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            txt = details.get("text") or ""
            exc = (details.get("exception") or {}).get("description") or ""
            msg = f"{txt} {exc}".strip()
            if msg and "fonts.googleapis.com" not in msg and "fonts.gstatic.com" not in msg:
                self._cdp_errors.append(f"exceptionThrown: {msg}")
        elif method == "Log.entryAdded":
            entry = params.get("entry") or {}
            if entry.get("level") == "error":
                txt = str(entry.get("text") or "")
                url = str(entry.get("url") or "")
                # Ignore blocked font stylesheet/font fetch errors & intentional 404/403 route tests
                if (
                    "fonts.googleapis.com" in url
                    or "fonts.gstatic.com" in url
                    or "ERR_BLOCKED_BY_CLIENT" in txt
                    or "/insights" in url
                    or url.endswith("/favicon.ico")
                ):
                    return
                self._cdp_errors.append(f"log.error: {txt} ({url})")

    def call(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self._msg_id += 1
        target_id = self._msg_id
        self._ws_send({"id": target_id, "method": method, "params": params or {}})
        while True:
            incoming = self._ws_recv_msg()
            if "method" in incoming:
                self._handle_event(incoming)
                continue
            if incoming.get("id") == target_id:
                if "error" in incoming:
                    raise AssertionError(f"CDP error for {method}: {incoming['error']}")
                return incoming

    def eval(self, js_expr: str) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {"expression": js_expr, "awaitPromise": True, "returnByValue": True},
        )
        inner = res.get("result") or {}
        if "exceptionDetails" in inner:
            raise AssertionError(f"CDP JS exception: {inner['exceptionDetails']}")
        return (inner.get("result") or {}).get("value")

    def pump(self, ms: int = 100) -> None:
        self.eval(f"new Promise((r) => setTimeout(() => r(true), {int(ms)}))")

    def wait_until(self, js_bool_expr: str, what: str, timeout_ms: int = 10000) -> None:
        deadline = time.time() + timeout_ms / 1000.0
        while True:
            if self.eval(f"new Promise((r) => setTimeout(() => r(Boolean({js_bool_expr})), 50))"):
                return
            if time.time() > deadline:
                raise AssertionError(f"Timed out after {timeout_ms}ms waiting for: {what}")

    # ---- Page & Viewport & Cookies ----------------------------------------
    def set_viewport(self, width: int, height: int, *, mobile: bool = False, dpr: int = 1) -> None:
        self.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": int(width),
                "height": int(height),
                "deviceScaleFactor": int(dpr),
                "mobile": bool(mobile),
            },
        )

    def inject_session_cookie(self, base_url: str, client: VacationPlannerTestClient) -> None:
        raw_val = client.cookies.get("fvp_session")
        assert raw_val, "Client does not have an active fvp_session cookie"
        res = self.call(
            "Network.setCookie",
            {
                "name": "fvp_session",
                "value": raw_val,
                "url": base_url.rstrip("/") + "/",
                "httpOnly": True,
                "sameSite": "Lax",
            },
        )
        assert res.get("result", {}).get("success") is True, f"Network.setCookie failed: {res}"

    def clear_cookies(self) -> None:
        self.call("Network.clearBrowserCookies")

    def navigate(self, url: str, *, wait_ready: bool = True, timeout_ms: int = 15000) -> None:
        self.call("Page.navigate", {"url": url})
        if wait_ready:
            self.wait_until("document.readyState === 'complete'", f"load {url}", timeout_ms=timeout_ms)
            self.eval(_CDP_HELPER_LIB_JS)

    def reload(self, *, timeout_ms: int = 15000) -> None:
        self.call("Page.reload", {"ignoreCache": True})
        self.wait_until("document.readyState === 'complete'", "page reload", timeout_ms=timeout_ms)
        self.eval(_CDP_HELPER_LIB_JS)

    # ---- Real User Input --------------------------------------------------
    def _mouse_click_at(self, x: float, y: float) -> None:
        for ev_type in ("mouseMoved", "mousePressed", "mouseReleased"):
            params: dict[str, Any] = {"type": ev_type, "x": float(x), "y": float(y)}
            if ev_type != "mouseMoved":
                params.update({"button": "left", "clickCount": 1})
            self.call("Input.dispatchMouseEvent", params)

    def real_click(self, selector: str, after_ms: int = 250) -> None:
        pt = self.eval(f"window.__fvpTest.clickPoint({json.dumps(selector)})")
        assert isinstance(pt, dict) and "err" not in pt, f"Cannot real-click {selector}: {pt}"
        self._mouse_click_at(pt["x"], pt["y"])
        self.pump(after_ms)

    def real_click_element_js(self, js_finder: str, what: str = "element", after_ms: int = 250) -> None:
        pt = self.eval(
            f"(() => {{ const el = ({js_finder}); return window.__fvpTest.clickPointForEl(el, {json.dumps(what)}); }})()"
        )
        assert isinstance(pt, dict) and "err" not in pt, f"Cannot real-click {what}: {pt}"
        self._mouse_click_at(pt["x"], pt["y"])
        self.pump(after_ms)

    def real_key(
        self,
        key: str,
        modifiers: int = 0,
        commands: Optional[list[str]] = None,
        after_ms: int = 160,
    ) -> None:
        code, vk = self._KEYS[key]
        base: dict[str, Any] = {
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": vk,
            "nativeVirtualKeyCode": vk,
            "modifiers": modifiers,
        }
        down = dict(base, type="rawKeyDown")
        if commands:
            down["commands"] = commands
        self.call("Input.dispatchKeyEvent", down)
        self.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))
        self.pump(after_ms)

    def real_type(self, text: str, after_ms: int = 160) -> None:
        self.call("Input.insertText", {"text": text})
        self.pump(after_ms)

    def real_replace_value(self, selector: str, text: str) -> None:
        self.real_click(selector, after_ms=120)
        self.real_key("a", modifiers=self.MOD_CTRL, commands=["selectAll"], after_ms=60)
        self.real_type(text)

    # ---- Inspection & Screenshots -----------------------------------------
    def vis(self, selector: str) -> bool:
        return bool(self.eval(f"window.__fvpTest && window.__fvpTest.vis({json.dumps(selector)})"))

    def rect(self, selector: str) -> Optional[dict[str, Any]]:
        return self.eval(f"window.__fvpTest ? window.__fvpTest.rect({json.dumps(selector)}) : null")

    def text(self, selector: str) -> str:
        return str(
            self.eval(
                f"(() => {{ const el = document.querySelector({json.dumps(selector)}); "
                f"return el ? el.textContent.replace(/\\s+/g, ' ').trim() : ''; }})()"
            )
            or ""
        )

    def element_at_center_is_inside(self, selector: str) -> tuple[bool, str]:
        info = self.eval(f"window.__fvpTest.elementAtCenterIsInside({json.dumps(selector)})")
        if not isinstance(info, dict):
            return False, str(info)
        return bool(info.get("ok")), str(info.get("desc") or "")

    def js_errors(self) -> list[str]:
        page_errs = list(self.eval("window.__fvpJsErrors || []") or [])
        return page_errs + list(self._cdp_errors)

    def clear_js_errors(self) -> None:
        self._cdp_errors.clear()
        self.eval("window.__fvpJsErrors = []; true")

    def capture_screenshot(self, name: str, *, full_page: bool = False) -> Optional[Path]:
        """If `FVP_E2E_SCREENSHOT_DIR` is set, save PNG screenshot `<dir>/<name>.png`."""
        out_dir_raw = os.environ.get("FVP_E2E_SCREENSHOT_DIR", "").strip()
        if not out_dir_raw:
            return None
        out_dir = Path(out_dir_raw)
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_name = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in name)
        out_path = out_dir / f"{safe_name}.png"
        params: dict[str, Any] = {"format": "png"}
        if full_page:
            params["captureBeyondViewport"] = True
        res = self.call("Page.captureScreenshot", params)
        b64_data = (res.get("result") or {}).get("data") or ""
        assert b64_data, f"Page.captureScreenshot returned empty data for {name}"
        png_bytes = base64.b64decode(b64_data)
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n"), "Invalid PNG header from Chrome CDP"
        out_path.write_bytes(png_bytes)
        return out_path


# ---------------------------------------------------------------------------
# Shared Static Cleanliness Scanner Helpers (R1 / R2 False-Positive-Free)
# ---------------------------------------------------------------------------
def iter_active_app_files() -> list[Path]:
    """Yield active source files under `backend/app/` and `frontend/` only."""
    files: list[Path] = []
    backend_app = PROJECT_ROOT / "backend" / "app"
    frontend_dir = PROJECT_ROOT / "frontend"
    for root, exts in (
        (backend_app, {".py", ".sql"}),
        (frontend_dir, {".html", ".js", ".css", ".webmanifest"}),
    ):
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            if "__pycache__" in p.parts:
                continue
            if p.suffix.lower() in exts:
                files.append(p)
    return files


# ---------------------------------------------------------------------------
# Additive Real-Click UI Navigation Helpers (100% backward-compatible)
# ---------------------------------------------------------------------------
def open_desktop_menu(browser: ChromeCDPSession, *, after_ms: int = 220) -> None:
    """Open desktop `#desktop-menu-dropdown` via real user click on `#btn-desktop-menu`."""
    if not browser.vis("#desktop-menu-dropdown"):
        browser.real_click("#btn-desktop-menu", after_ms=after_ms)
        browser.wait_until(
            "window.__fvpTest.vis('#desktop-menu-dropdown')",
            "#desktop-menu-dropdown visible after real click",
            timeout_ms=6000,
        )


def open_mobile_more_sheet(browser: ChromeCDPSession, *, after_ms: int = 250) -> None:
    """Open mobile `#mobile-more-sheet` via real user click on `#btn-mobile-dock-more`."""
    if not browser.vis("#mobile-more-sheet"):
        browser.real_click("#btn-mobile-dock-more", after_ms=after_ms)
        browser.wait_until(
            "window.__fvpTest.vis('#mobile-more-sheet')",
            "#mobile-more-sheet visible after real click",
            timeout_ms=6000,
        )


def toggle_locale_via_ui(browser: ChromeCDPSession, *, after_ms: int = 350) -> None:
    """Switch HE <-> EN through the real visible menu (desktop menu or mobile More sheet)."""
    if browser.vis("#btn-mobile-dock-more"):
        open_mobile_more_sheet(browser)
        browser.wait_until(
            "window.__fvpTest.vis('#btn-mobile-more-locale')",
            "#btn-mobile-more-locale visible inside mobile More sheet",
            timeout_ms=6000,
        )
        browser.real_click("#btn-mobile-more-locale", after_ms=after_ms)
    else:
        open_desktop_menu(browser)
        browser.wait_until(
            "window.__fvpTest.vis('#btn-toggle-locale')",
            "#btn-toggle-locale visible inside desktop menu",
            timeout_ms=6000,
        )
        browser.real_click("#btn-toggle-locale", after_ms=after_ms)


def toggle_calendar_via_ui(browser: ChromeCDPSession, *, after_ms: int = 350) -> None:
    """Open or close `#zone-calendar` via real click (desktop menu toggle, mobile More sheet to open, or `#btn-close-calendar` to close below 1024px)."""
    if browser.vis("#btn-mobile-dock-more"):
        if browser.vis("#zone-calendar"):
            browser.real_click("#btn-close-calendar", after_ms=after_ms)
        else:
            open_mobile_more_sheet(browser)
            browser.wait_until(
                "window.__fvpTest.vis('#btn-mobile-more-calendar')",
                "#btn-mobile-more-calendar visible inside mobile More sheet",
                timeout_ms=6000,
            )
            browser.real_click("#btn-mobile-more-calendar", after_ms=after_ms)
    else:
        open_desktop_menu(browser)
        browser.wait_until(
            "window.__fvpTest.vis('#btn-toggle-calendar')",
            "#btn-toggle-calendar visible inside desktop menu",
            timeout_ms=6000,
        )
        browser.real_click("#btn-toggle-calendar", after_ms=after_ms)


def open_search_filters_drawer(browser: ChromeCDPSession, *, after_ms: int = 250) -> None:
    """Expand `#search-secondary-drawer` via real click on `#btn-toggle-search-filters` if closed."""
    if not browser.vis("#search-secondary-drawer"):
        browser.real_click("#btn-toggle-search-filters", after_ms=after_ms)
        browser.wait_until(
            "window.__fvpTest.vis('#search-secondary-drawer')",
            "#search-secondary-drawer visible after real click",
            timeout_ms=6000,
        )


def click_card_more_item(
    browser: ChromeCDPSession,
    item_selector: str,
    *,
    card_selector: str = "#proposals-container .proposal-card",
    card_index: int = 0,
    scope_js: Optional[str] = None,
    after_ms: int = 350,
) -> None:
    """Open a card's `⋯` overflow menu via real click, then real-click `item_selector` inside it."""
    if scope_js is not None:
        card_expr = (
            f"((() => {{ const root = ({scope_js}); "
            f"return root ? root.querySelectorAll('.proposal-card')[{int(card_index)}] || null : null; }})())"
        )
    else:
        card_expr = f"(document.querySelectorAll({json.dumps(card_selector)})[{int(card_index)}] || null)"

    more_btn_js = f"(() => {{ const c = {card_expr}; return c ? c.querySelector('.btn-card-more') : null; }})()"
    item_js = (
        f"(() => {{ const c = {card_expr}; "
        f"return c ? c.querySelector({json.dumps(item_selector)}) : null; }})()"
    )
    item_vis_js = (
        f"(() => {{ const c = {card_expr}; if (!c) return false; "
        f"const menu = c.querySelector('.card-more-menu'); "
        f"const item = c.querySelector({json.dumps(item_selector)}); "
        f"return Boolean(menu && !menu.hidden && window.__fvpTest.vis(menu) && item && window.__fvpTest.vis(item)); }})()"
    )

    if not browser.eval(item_vis_js):
        browser.real_click_element_js(more_btn_js, what=f"card[{card_index}] .btn-card-more", after_ms=220)
        browser.wait_until(
            item_vis_js,
            f"card[{card_index}] overflow menu item {item_selector} visible",
            timeout_ms=6000,
        )
    browser.real_click_element_js(item_js, what=f"card[{card_index}] {item_selector}", after_ms=after_ms)

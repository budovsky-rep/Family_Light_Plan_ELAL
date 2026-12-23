"""Black-box acceptance and regression tests for the AI Executive Briefing feature.

Covers SPEC.md & ORIGINAL_REQUEST.md invariants:
- Zero-PII grounded payload construction across all 6 data sources (including utm_campaigns & demand_heatmap)
- Dual-provider Zero Lock-in (Vertex AI global & regional + GCE Metadata token caching, AI Studio header auth, disabled)
- Vertex AI v1 compatibility (explicit role="user", strict OpenAPI subset responseSchema, nullable optional blocks)
- Server-side allowlist sanitization, forbidden copy scrubbing, and deterministic critical guardrail merging
- SQLite app_admin_settings cache isolation (tables_count == 24, hidden from /api/v1/admin/settings),
  6h staleness, 10s cooldown, force semantics, per-key single-flight concurrency lock, and cache invalidation
- Admin auth (401/403), CSRF protection, 422 validation, legacy deterministic briefing preservation,
  and non-clobbering graceful fallback without secret leaks
- Static frontend, SW v39, TARGET_ALLOWLIST DOM coverage, and deploy_argolis_gcp.sh invariants
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error

from backend.app.main import VacationPlannerTestClient


REPO_ROOT = Path(__file__).resolve().parents[1]
ADMIN_EMAIL = "owner-ai-briefing@gmail.com"
REGULAR_EMAIL = "regular-user@gmail.com"

FORBIDDEN_PII_KEYS = frozenset(
    {
        "email",
        "user_email",
        "ip",
        "ip_address",
        "remote_addr",
        "user_id",
        "visitor_day_hash",
        "session_id",
        "csrf_token",
        "access_token",
        "api_key",
        "phone",
        "recipient_email_sha256",
    }
)

FORBIDDEN_VERTEX_SCHEMA_KEYS = frozenset(
    {"additionalProperties", "minLength", "maxLength", "$schema"}
)


class _EnvCtx:
    """Scoped os.environ override that restores prior state cleanly."""

    def __init__(self, updates: dict[str, str | None]) -> None:
        self._updates = updates
        self._prev: dict[str, str | None] = {}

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


class _FakeClock:
    """Controllable wall + monotonic clock for deterministic staleness/cooldown/token-expiry tests."""

    def __init__(self, start_dt: datetime | None = None, start_mono: float = 1000.0) -> None:
        self.dt = start_dt or datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
        self.mono = float(start_mono)

    def now(self) -> datetime:
        return self.dt

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.dt = self.dt + timedelta(seconds=seconds)
        self.mono += seconds


class _MockURLResponse:
    """Minimal context-manager HTTP response stub for urllib.request.urlopen patching."""

    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self._body = body.encode("utf-8")

    def read(self, size: int = -1) -> bytes:
        return self._body if size is None or size < 0 else self._body[:size]

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "_MockURLResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _base_env(**overrides: str | None) -> dict[str, str | None]:
    env: dict[str, str | None] = {
        "VACATION_PLANNER_ADMIN_EMAILS": ADMIN_EMAIL,
        "VACATION_PLANNER_AUTH_TEST_MODE": "1",
        "ELAL_LIVE_FETCH_ENABLED": "0",
        "AI_PROVIDER": None,
        "VERTEX_PROJECT_ID": None,
        "VERTEX_LOCATION": None,
        "GEMINI_MODEL": None,
        "GEMINI_API_KEY": None,
        "AI_BRIEFING_TIMEOUT_SECONDS": None,
        "AI_BRIEFING_STALE_HOURS": None,
        "AI_BRIEFING_COOLDOWN_SECONDS": None,
    }
    env.update(overrides)
    return env


def _login_user(client: VacationPlannerTestClient, email: str) -> dict:
    with _EnvCtx({"VACATION_PLANNER_AUTH_TEST_MODE": "1", "ELAL_LIVE_FETCH_ENABLED": "0"}):
        resp = client.post(
            "/api/v1/auth/test-login",
            json={"email": email, "display_name": email.split("@", 1)[0]},
        )
        assert resp.status_code == 200, f"test-login failed: {resp.status_code} {resp.text}"
        sess = client.get("/api/v1/auth/session")
        assert sess.status_code == 200, f"session fetch failed: {sess.status_code} {sess.text}"
        return sess.json()


def _wrap_gemini_json(briefing_obj: dict) -> str:
    return json.dumps(
        {
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [{"text": json.dumps(briefing_obj, ensure_ascii=False)}],
                    },
                    "finishReason": "STOP",
                }
            ]
        },
        ensure_ascii=False,
    )


def _sample_llm_briefing(
    *,
    headline_he: str = "ביקוש גבוה לרומא ואתונה בפסח עם פער המרה במובייל",
    headline_en: str = "Strong Pesach demand for Rome and Athens with mobile conversion gap",
    items: list[dict] | None = None,
    top_priority_action: dict | None = None,
    campaign_idea: dict | None = None,
    omit_optional: bool = False,
) -> dict:
    obj: dict = {
        "executive_headline_he": headline_he,
        "executive_headline_en": headline_en,
        "items": items
        if items is not None
        else [
            {
                "id": "ai_zero_bonus_rom",
                "category": "problem",
                "severity": "warning",
                "title_he": "חיפושים ללא מושבי בונוס לרומא",
                "title_en": "Zero bonus seats on Rome searches",
                "body_he": "51.7% מהחיפושים בפסח נתקלו במחסור מושבי בונוס.",
                "body_en": "51.7% of Pesach searches hit zero bonus availability.",
                "action_he": "עודדו הפעלת צייד המושבים ביעד רומא.",
                "action_en": "Promote Bonus-Seat Hunter alerts for Rome.",
                "metric_badge": "51.7%",
                "target_tab": "overview",
                "target_element_id": "atc-zero-results-panel",
            },
            {
                "id": "ai_strong_tuesday",
                "category": "strength",
                "severity": "positive",
                "title_he": "קפיצה בחיפושים בימי שלישי",
                "title_en": "Strong Tuesday search lift",
                "body_he": "מבצעי יום שלישי מושכים קהל חוזר עם המרה גבוהה.",
                "body_en": "Tuesday deal windows drive returning high-intent users.",
                "action_he": "שמרו על סנכרון מלאי מוקדם בבוקר יום שלישי.",
                "action_en": "Keep early Tuesday morning inventory syncs.",
                "metric_badge": "+35%",
                "target_tab": "audience",
                "target_element_id": "atc-israel-time-panel",
            },
            {
                "id": "ai_mailing_opp",
                "category": "opportunity",
                "severity": "opportunity",
                "title_he": "הזדמנות לקמפיין יעדים חמים",
                "title_en": "Hot destinations campaign opportunity",
                "body_he": "יש מושבים זמינים ביעדי אירופה עם ביקוש ער.",
                "body_en": "Live European seats match active user demand.",
                "action_he": "הפיקו טיוטת דיוור בסטודיו הדיוור.",
                "action_en": "Draft a targeted newsletter in Mailing Studio.",
                "metric_badge": "ATH / ROM",
                "target_tab": "mailing",
                "target_element_id": "atc-mailing-studio",
            },
        ],
    }
    if not omit_optional:
        obj["top_priority_action"] = (
            top_priority_action
            if top_priority_action is not None
            else {
                "title_he": "צמצום נטישה בחיפושים ללא בונוס",
                "title_en": "Reduce drop-off on zero-bonus searches",
                "action_he": "הפנו משתמשי רומא לצייד המושבים.",
                "action_en": "Guide Rome searchers to Bonus-Seat Hunter.",
                "target_tab": "overview",
                "target_element_id": "atc-zero-results-panel",
            }
        )
        obj["campaign_idea"] = (
            campaign_idea
            if campaign_idea is not None
            else {
                "title_he": "מבצע מושבי בונוס לאתונה ורומא",
                "title_en": "Bonus seat drop for Athens and Rome",
                "rationale_he": "ביקוש גבוה בפסח לצד זמינות מושבים טרייה.",
                "rationale_en": "High Pesach demand paired with fresh bonus inventory.",
                "suggested_hook_he": "מושבי בונוס חדשים לרומא ואתונה לפסח",
                "suggested_campaign_type": "heatmap_hot_drop",
            }
        )
    return obj


def _walk_keys(obj: object) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found.update(_walk_keys(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            found.update(_walk_keys(item))
    return found


def _extract_brace_block(source: str, header_regex: str) -> str:
    m = re.search(header_regex, source)
    if not m:
        raise AssertionError(f"Could not find block matching {header_regex!r}")
    start = source.index("{", m.start())
    depth = 0
    for idx in range(start, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Unbalanced braces for {header_regex!r}")


def _seed_rich_analytics_db(
    client: VacationPlannerTestClient,
    *,
    fresh_inventory: bool = True,
    with_smtp_failures: bool = False,
    with_bug_feedback: bool = False,
) -> None:
    """Seed realistic users, usage_events, alerts, deliveries, feedback, and inventory."""
    today = datetime.now(UTC).date()
    today_iso = today.isoformat()
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    with client.router.repository.connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO users (
                id, google_sub, email, display_name, notification_email,
                notifications_enabled, created_at, last_login_at
            ) VALUES
                ('u-alice-secret', 'sub-alice', 'alice.secret@example.com', 'Alice SecretName',
                 'alice.secret@example.com', 1, ?, ?),
                ('u-bob-private', 'sub-bob', 'bob.private@gmail.com', 'Bob PrivateName',
                 'bob.private@gmail.com', 1, ?, ?)
            """,
            (now_iso, now_iso, now_iso, now_iso),
        )

        # Page visits & UTM attribution (with intentionally planted PII/IP in UTM campaign metadata!)
        for idx in range(12):
            vhash = f"deadbeef{idx:024d}"
            uid = "u-alice-secret" if idx < 4 else None
            meta = json.dumps(
                {
                    "path": "/",
                    "source": "client_js",
                    "utm_source": "newsletter",
                    "utm_medium": "email",
                    "utm_campaign": "promo_leak@example.com_203.0.113.77",
                }
            )
            conn.execute(
                """
                INSERT INTO usage_events (
                    event_type, event_date, visitor_day_hash, user_id, is_authenticated,
                    is_zero_result, is_zero_bonus_seats,
                    locale, viewport_bucket, referrer_host, ua_family,
                    metadata_json, created_at
                ) VALUES (
                    'page_visit', ?, ?, ?, ?,
                    0, 0,
                    'he', 'mobile', 'mail.google.com', 'chrome',
                    ?, ?
                )
                """,
                (today_iso, vhash, uid, 1 if uid else 0, meta, now_iso),
            )

        # Searches (mix of normal and zero-bonus)
        for idx in range(16):
            vhash = f"cafebabe{idx:024d}"
            uid = "u-alice-secret" if idx % 3 == 0 else None
            is_zero = 1 if idx < 9 else 0
            conn.execute(
                """
                INSERT INTO usage_events (
                    event_type, event_date, visitor_day_hash, user_id, is_authenticated,
                    destination_iata, destinations_json, holiday_code, travel_month,
                    seated_passengers_count, results_count, bonus_results_count,
                    is_zero_result, is_zero_bonus_seats, locale, viewport_bucket,
                    referrer_host, ua_family, metadata_json, created_at
                ) VALUES (
                    'search_executed', ?, ?, ?, ?,
                    ?, ?, 'PESACH', '2027-04',
                    4, ?, ?,
                    ?, ?, 'he', 'desktop',
                    'google.com', 'chrome', '{"trigger":"user","is_auto_load":false}', ?
                )
                """,
                (
                    today_iso,
                    vhash,
                    uid,
                    1 if uid else 0,
                    "ROM" if idx % 2 == 0 else "ATH",
                    '["ROM"]' if idx % 2 == 0 else '["ATH"]',
                    0 if is_zero else 4,
                    0 if is_zero else 2,
                    is_zero,
                    is_zero,
                    now_iso,
                ),
            )

        # Outbound booking clicks
        for idx in range(3):
            conn.execute(
                """
                INSERT INTO usage_events (
                    event_type, event_date, visitor_day_hash, user_id, is_authenticated,
                    destination_iata, proposal_id, outbound_target, locale, viewport_bucket,
                    metadata_json, created_at
                ) VALUES (
                    'outbound_booking_click', ?, ?, 'u-alice-secret', 1,
                    'ATH', ?, 'ELAL_BOOKING', 'he', 'desktop',
                    '{"source":"search"}', ?
                )
                """,
                (today_iso, f"feedface{idx:024d}", f"prop-{idx}", now_iso),
            )

        # Saved alert + deliveries
        conn.execute(
            """
            INSERT OR IGNORE INTO saved_alerts (
                id, user_id, alert_name, destination_iatas_json, expanded_airport_iatas_json,
                date_selection_mode, holiday_code, window_start_date, window_end_date,
                unsubscribe_token_sha256, status, notify_email, created_at
            ) VALUES (
                'al-ai-1', 'u-alice-secret', 'Rome Pesach', '["ROM"]', '["FCO"]',
                'HOLIDAY_DIRECT_INTENT', 'PESACH', '2027-04-20', '2027-04-29',
                ?, 'ACTIVE', 1, ?
            )
            """,
            ("7" * 64, now_iso),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO alert_deliveries (
                id, alert_id, user_id, match_fingerprint, matched_flights_json,
                delivery_status, sent_at
            ) VALUES ('del-sent-1', 'al-ai-1', 'u-alice-secret', 'fp-s1', '[]', 'SENT', ?)
            """,
            (now_iso,),
        )
        if with_smtp_failures:
            for i in range(3):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO alert_deliveries (
                        id, alert_id, user_id, match_fingerprint, matched_flights_json,
                        delivery_status, error_code, sent_at
                    ) VALUES (?, 'al-ai-1', 'u-alice-secret', ?, '[]', 'FAILED_SMTP', 'SMTP_550', ?)
                    """,
                    (f"del-fail-{i}", f"fp-f{i}", now_iso),
                )

        if with_bug_feedback:
            conn.execute(
                """
                INSERT INTO feedback_submissions (
                    id, ref_code, category, message, reply_email, user_id,
                    is_authenticated, locale, context_json, has_screenshot,
                    delivery_status, created_at
                ) VALUES (
                    'fb-bug-1', 'BF-AI-001', 'bug',
                    'Broken filter for alice.secret@example.com from 203.0.113.77',
                    'alice.secret@example.com', 'u-alice-secret',
                    1, 'he', '{}', 0, 'SENT', ?
                )
                """,
                (now_iso,),
            )

        if fresh_inventory:
            expires_iso = (datetime.now(UTC) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
            # Seed a fresh bonus inventory slice so stale_inventory does NOT trigger unless desired
            conn.execute(
                """
                INSERT OR REPLACE INTO elal_bonus_availability (
                    id, origin_iata, destination_iata, direction, flight_number,
                    operating_carrier, flight_date, departure_time_local, arrival_time_local,
                    economy_award_seats, economy_seats_is_two_plus, economy_rbd_code,
                    award_zone, economy_points_per_pax, taxes_usd_per_pax,
                    fetched_at, expires_at
                ) VALUES (
                    'LY541_2027-04-22', 'TLV', 'ATH', 'OUTBOUND', 'LY541',
                    'LY', '2027-04-22', '08:00', '10:15',
                    4, 1, 'E',
                    'ZONE_A', 12000, 45.0,
                    ?, ?
                )
                """,
                (now_iso, expires_iso),
            )
        else:
            # Remove auto-seeded bonus rows so inventory is genuinely stale
            conn.execute("DELETE FROM elal_bonus_availability")


class TestAIBriefing(unittest.TestCase):
    def test_grounded_payload_six_sources_and_zero_pii(self) -> None:
        """build_grounded_briefing_payload includes all 6 domains and leaks ZERO PII to prompt/LLM."""
        from backend.app.ai_briefing_service import AIBriefingService

        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(
                AI_PROVIDER="aistudio",
                GEMINI_API_KEY="super-secret-gemini-key-999",
                GEMINI_MODEL="gemini-3.8-flash",
            )
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "pii.db")
            _seed_rich_analytics_db(client, fresh_inventory=True, with_bug_feedback=True)

            captured_bodies: list[str] = []

            def fake_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                captured_bodies.append(body.decode("utf-8"))
                return 200, _wrap_gemini_json(_sample_llm_briefing())

            svc = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=fake_http,
            )

            grounded = svc.build_grounded_briefing_payload({"range": "30d", "exclude_admin": "1"})
            payload = grounded[0] if isinstance(grounded, tuple) else grounded
            self.assertIsInstance(payload, dict)

            # All 6 data domains must be present (deterministic_signals + demand_heatmap together form #6)
            for domain_key in (
                "summary",
                "funnel",
                "zero_results",
                "alerts",
                "audience",
                "deterministic_signals",
                "demand_heatmap",
            ):
                self.assertIn(domain_key, payload, f"Grounded payload missing domain {domain_key!r}")

            # Audience uses actual backend key utm_campaigns (not utm_attribution)
            self.assertIn("utm_campaigns", payload["audience"])

            # Forbidden PII keys must NOT exist anywhere in payload
            all_keys = _walk_keys(payload)
            leaked_keys = sorted(all_keys & FORBIDDEN_PII_KEYS)
            self.assertEqual(leaked_keys, [], f"Forbidden PII keys leaked into grounded payload: {leaked_keys}")

            # Generate full briefing so we also inspect the exact HTTP prompt body sent to the LLM
            res = svc.generate_ai_briefing({"range": "30d", "exclude_admin": "1"}, force=True)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(len(captured_bodies), 1)
            self.assertRegex(res["briefing"]["data_fingerprint"], r"^[0-9a-f]{16}$")

            payload_str = json.dumps(payload, ensure_ascii=False)
            llm_body_str = captured_bodies[0]

            forbidden_values = (
                "alice.secret@example.com",
                "bob.private@gmail.com",
                "promo_leak@example.com",
                "Alice SecretName",
                "Bob PrivateName",
                "203.0.113.77",
                "u-alice-secret",
                "u-bob-private",
                "deadbeef000000000000000000000000",
                "super-secret-gemini-key-999",
            )
            for secret in forbidden_values:
                self.assertNotIn(secret, payload_str, f"PII/secret {secret!r} leaked into grounded payload")
                self.assertNotIn(secret, llm_body_str, f"PII/secret {secret!r} leaked into LLM request body")

            # Generic email & IPv4 regex guard across the entire prompt sent to LLM
            self.assertIsNone(
                re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", payload_str),
                f"Email pattern found in grounded payload: {payload_str[:500]}",
            )
            self.assertIsNone(
                re.search(r"\b(?:203\.0\.113\.\d+|198\.51\.100\.\d+)\b", payload_str),
                "IPv4 address found in grounded payload",
            )

    def test_providers_vertex_global_regional_aistudio_disabled_and_schema_compat(self) -> None:
        """Verify Vertex AI (global + regional + Metadata token cache + schema), AI Studio header auth, disabled, and urllib transport."""
        from backend.app.ai_briefing_service import AIBriefingService

        with tempfile.TemporaryDirectory() as tmpdir:
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "providers.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)

            # --- 1. Vertex AI global with Metadata auto-project + token caching ---
            clock = _FakeClock()
            meta_calls: list[str] = []
            http_calls: list[tuple[str, dict[str, str], dict]] = []

            def fake_meta(url: str, timeout: float) -> tuple[int, str]:
                meta_calls.append(url)
                if "project-id" in url:
                    return 200, "family-trip-planner-514920"
                if "token" in url:
                    token_num = sum(1 for u in meta_calls if "token" in u)
                    return 200, json.dumps(
                        {"access_token": f"test-access-tok-{token_num}", "expires_in": 3600, "token_type": "Bearer"}
                    )
                return 404, "not found"

            def fake_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                http_calls.append((url, dict(headers), json.loads(body.decode("utf-8"))))
                return 200, _wrap_gemini_json(_sample_llm_briefing())

            with _EnvCtx(_base_env(AI_PROVIDER="vertex", VERTEX_LOCATION="global", GEMINI_MODEL="gemini-3.8-flash")):
                svc = AIBriefingService(
                    client.router.repository,
                    client.router.analytics_service,
                    client.router.demand_heatmap_service,
                    http_request_fn=fake_http,
                    metadata_fetch_fn=fake_meta,
                    now_fn=clock.now,
                    monotonic_fn=clock.monotonic,
                )
                r1 = svc.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
                self.assertEqual(r1["provider"], "vertex")
                self.assertTrue(r1["ai_configured"])
                self.assertEqual(r1["model"], "gemini-3.8-flash")
                self.assertEqual(r1["briefing"]["source"], "ai")
                self.assertEqual(len(http_calls), 1)

                url1, hdrs1, req1 = http_calls[0]
                self.assertEqual(
                    url1,
                    "https://aiplatform.googleapis.com/v1/projects/family-trip-planner-514920/"
                    "locations/global/publishers/google/models/gemini-3.8-flash:generateContent",
                )
                lower_hdrs1 = {k.lower(): v for k, v in hdrs1.items()}
                self.assertEqual(lower_hdrs1.get("authorization"), "Bearer test-access-tok-1")

                # Vertex AI v1 schema & contents contract
                self.assertIsInstance(req1.get("contents"), list)
                self.assertGreaterEqual(len(req1["contents"]), 1)
                for content_item in req1["contents"]:
                    self.assertEqual(content_item.get("role"), "user", "Vertex AI v1 requires role='user' in contents")
                    self.assertTrue(content_item.get("parts"))
                self.assertIn("systemInstruction", req1)

                gen_cfg = req1.get("generationConfig") or {}
                self.assertEqual(gen_cfg.get("responseMimeType"), "application/json")
                schema = gen_cfg.get("responseSchema")
                self.assertIsInstance(schema, dict)
                schema_keys = _walk_keys(schema)
                forbidden_found = sorted(schema_keys & FORBIDDEN_VERTEX_SCHEMA_KEYS)
                self.assertEqual(
                    forbidden_found,
                    [],
                    f"responseSchema contains forbidden Vertex AI v1 keywords: {forbidden_found}",
                )
                top_required = set(schema.get("required") or [])
                top_props = schema.get("properties") or {}
                for opt_field in ("campaign_idea", "top_priority_action"):
                    self.assertNotIn(opt_field, top_required, f"{opt_field} must not be in top-level required")
                    self.assertTrue(
                        top_props.get(opt_field, {}).get("nullable") is True,
                        f"{opt_field} must set nullable=True in responseSchema",
                    )

                # Token caching: advance 20s (past cooldown, within token TTL) -> token NOT re-fetched
                clock.advance(20)
                r2 = svc.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
                self.assertTrue(r2["regenerated"])
                token_fetches_before_expiry = sum(1 for u in meta_calls if "token" in u)
                self.assertEqual(token_fetches_before_expiry, 1, "Metadata access_token must be cached across calls")

                # Advance past token TTL (expires_in - 60) -> token IS re-fetched
                clock.advance(3600)
                r3 = svc.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
                self.assertTrue(r3["regenerated"])
                token_fetches_after_expiry = sum(1 for u in meta_calls if "token" in u)
                self.assertEqual(token_fetches_after_expiry, 2, "Expired metadata token must be refreshed")
                self.assertEqual(
                    {k.lower(): v for k, v in http_calls[-1][1].items()}.get("authorization"),
                    "Bearer test-access-tok-2",
                )

            # --- 2. Vertex AI regional endpoint (e.g. europe-west1) ---
            regional_calls: list[str] = []

            def fake_http_reg(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                regional_calls.append(url)
                return 200, _wrap_gemini_json(_sample_llm_briefing())

            with _EnvCtx(
                _base_env(
                    AI_PROVIDER="vertex",
                    VERTEX_PROJECT_ID="custom-proj-123",
                    VERTEX_LOCATION="europe-west1",
                    GEMINI_MODEL="gemini-3.5-flash",
                )
            ):
                svc_reg = AIBriefingService(
                    client.router.repository,
                    client.router.analytics_service,
                    client.router.demand_heatmap_service,
                    http_request_fn=fake_http_reg,
                    metadata_fetch_fn=fake_meta,
                )
                r_reg = svc_reg.generate_ai_briefing({"range": "14d", "exclude_admin": "1"}, force=True)
                self.assertEqual(r_reg["briefing"]["source"], "ai")
                self.assertEqual(
                    regional_calls[0],
                    "https://europe-west1-aiplatform.googleapis.com/v1/projects/custom-proj-123/"
                    "locations/europe-west1/publishers/google/models/gemini-3.5-flash:generateContent",
                )

            # --- 3. AI Studio provider via default urllib.request.urlopen (header auth, never query string) ---
            urlopen_records: list[tuple[str, dict[str, str]]] = []

            def fake_urlopen(req, *args, **kwargs):  # type: ignore[no-untyped-def]
                url = req.full_url if hasattr(req, "full_url") else str(req)
                hdrs = dict(req.header_items()) if hasattr(req, "header_items") else {}
                urlopen_records.append((url, hdrs))
                return _MockURLResponse(200, _wrap_gemini_json(_sample_llm_briefing()))

            with _EnvCtx(
                _base_env(
                    AI_PROVIDER="aistudio",
                    GEMINI_API_KEY="AIza-test-header-only-secret",
                    GEMINI_MODEL="gemini-3.8-flash",
                )
            ), patch("urllib.request.urlopen", side_effect=fake_urlopen):
                svc_ai = AIBriefingService(
                    client.router.repository,
                    client.router.analytics_service,
                    client.router.demand_heatmap_service,
                )
                r_ai = svc_ai.generate_ai_briefing({"range": "30d", "exclude_admin": "1"}, force=True)
                self.assertEqual(r_ai["provider"], "aistudio")
                self.assertTrue(r_ai["ai_configured"])
                self.assertEqual(r_ai["briefing"]["source"], "ai")
                self.assertEqual(len(urlopen_records), 1)
                ai_url, ai_hdrs = urlopen_records[0]
                self.assertEqual(
                    ai_url,
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
                )
                self.assertNotIn("AIza-test-header-only-secret", ai_url, "API key must NEVER be placed in URL")
                lower_ai_hdrs = {k.lower(): v for k, v in ai_hdrs.items()}
                self.assertEqual(lower_ai_hdrs.get("x-goog-api-key"), "AIza-test-header-only-secret")

            # --- 4. Disabled provider & auto-detection fallback ---
            with _EnvCtx(_base_env(AI_PROVIDER="disabled", GEMINI_API_KEY="ignored", VERTEX_PROJECT_ID="ignored")):
                svc_dis = AIBriefingService(
                    client.router.repository,
                    client.router.analytics_service,
                    client.router.demand_heatmap_service,
                    http_request_fn=lambda *a: self.fail("HTTP must not be called when AI_PROVIDER=disabled"),
                )
                g_dis = svc_dis.get_cached_briefing({"range": "7d", "exclude_admin": "1"})
                self.assertFalse(g_dis["ai_configured"])
                self.assertEqual(g_dis["provider"], "disabled")
                p_dis = svc_dis.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
                self.assertFalse(p_dis["ai_configured"])
                self.assertEqual(p_dis["briefing"]["source"], "deterministic_fallback")
                self.assertTrue(p_dis["briefing"]["is_fallback"])
                self.assertEqual(p_dis["briefing"]["fallback_reason"], "ai_not_configured")

            # Auto-detect when AI_PROVIDER is unset: metadata fails + GEMINI_API_KEY present -> aistudio
            with _EnvCtx(_base_env(AI_PROVIDER="", GEMINI_API_KEY="auto-aistudio-key")):
                svc_auto = AIBriefingService(
                    client.router.repository,
                    client.router.analytics_service,
                    client.router.demand_heatmap_service,
                    http_request_fn=fake_http,
                    metadata_fetch_fn=lambda u, t: (_ for _ in ()).throw(OSError("no metadata server")),
                )
                cfg = svc_auto.resolve_provider_config()
                self.assertEqual(cfg["provider"], "aistudio")
                self.assertTrue(cfg["ai_configured"])

    def test_sanitization_allowlist_empty_normalization_and_critical_guardrail_merge(self) -> None:
        """Verify server-side allowlist stripping, copy scrubbing, None normalization, and deterministic critical merging."""
        from backend.app.ai_briefing_service import AIBriefingService

        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="san-test-key")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "sanitize.db")
            # Seed stale inventory (fresh_inventory=False) + SMTP failures -> triggers deterministic critical alerts!
            _seed_rich_analytics_db(client, fresh_inventory=False, with_smtp_failures=True)

            # Build malicious/hallucinated LLM payload (8 items -> capped to 6, invalid tabs/IDs, forbidden copy)
            raw_items = [
                {
                    "id": "ai_valid_overview",
                    "category": "opportunity",
                    "severity": "opportunity",
                    "title_he": "יעד חם",
                    "title_en": "Hot dest",
                    "body_he": "ביקוש טוב",
                    "body_en": "Good demand",
                    "action_he": "בדקו",
                    "action_en": "Check",
                    "metric_badge": "10",
                    "target_tab": "overview",
                    "target_element_id": "atc-zero-results-panel",
                },
                {
                    "id": "ai_fake_dom_id",
                    "category": "problem",
                    "severity": "warning",
                    "title_he": "זיהוי מומצא",
                    "title_en": "Invented DOM ID",
                    "body_he": "בדיקה",
                    "body_en": "Test",
                    "action_he": "פעולה",
                    "action_en": "Act",
                    "metric_badge": "40%",
                    "target_tab": "alerts",
                    "target_element_id": "atc-hallucinated-nonexistent-widget",
                },
                {
                    "id": "ai_fake_tab",
                    "category": "strength",
                    "severity": "positive",
                    "title_he": "טאב לא קיים",
                    "title_en": "Invalid tab",
                    "body_he": "בדיקה",
                    "body_en": "Test",
                    "action_he": "פעולה",
                    "action_en": "Act",
                    "metric_badge": "99%",
                    "target_tab": "secret_nonexistent_tab",
                    "target_element_id": "atc-kpi-total-searches",
                },
            ] + [
                {
                    "id": f"ai_extra_{i}",
                    "category": "strength",
                    "severity": "positive",
                    "title_he": f"תובנה {i}",
                    "title_en": f"Item {i}",
                    "body_he": "גוף",
                    "body_en": "Body",
                    "action_he": "פעולה",
                    "action_en": "Action",
                    "metric_badge": str(i),
                    "target_tab": "mailing",
                    "target_element_id": "atc-mailing-studio",
                }
                for i in range(4, 9)
            ]

            llm_payload = _sample_llm_briefing(
                items=raw_items,
                top_priority_action={
                    "title_he": "פעולה מובילה",
                    "title_en": "Top action",
                    "action_he": "בצעו כעת",
                    "action_en": "Do now",
                    "target_tab": "overview",
                    "target_element_id": "atc-made-up-hero-id",
                },
                campaign_idea={
                    "title_he": "קמפיין חדש",
                    "title_en": "New campaign",
                    "rationale_he": "שירות חינם לתמיד לכולם - free forever",
                    "rationale_en": "Free forever flights for all",
                    "suggested_hook_he": "טסים חינם לתמיד לרומא ואתונה בפסח במבצע ענק שלא יחזור לעולם",
                    "suggested_campaign_type": "totally_invalid_campaign_type",
                },
            )

            clock = _FakeClock()
            svc = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=lambda *a: (200, _wrap_gemini_json(llm_payload)),
                now_fn=clock.now,
                monotonic_fn=clock.monotonic,
            )

            res = svc.generate_ai_briefing({"range": "30d", "exclude_admin": "1"}, force=True)
            briefing = res["briefing"]
            self.assertEqual(briefing["source"], "ai")

            # 1. top_priority_action hallucinated DOM ID stripped, valid tab kept
            tpa = briefing["top_priority_action"]
            self.assertIsNotNone(tpa)
            self.assertEqual(tpa["target_tab"], "overview")
            self.assertEqual(tpa["target_element_id"], "")

            # 2. campaign_idea sanitized: type fallback + hook <= 42 chars + forbidden "חינם לתמיד" / "free forever" scrubbed
            ci = briefing["campaign_idea"]
            self.assertIsNotNone(ci)
            self.assertEqual(ci["suggested_campaign_type"], "heatmap_hot_drop")
            self.assertLessEqual(len(ci["suggested_hook_he"]), 42)
            for field_val in (ci["suggested_hook_he"], ci["rationale_he"], ci["rationale_en"]):
                self.assertNotIn("חינם לתמיד", field_val)
                self.assertNotIn("free forever", field_val.lower())

            # 3. Deterministic critical guardrails merged to TOP of items with source="deterministic_guardrail"
            items = briefing["items"]
            guardrail_items = [it for it in items if it.get("source") == "deterministic_guardrail"]
            ai_items = [it for it in items if it.get("source") != "deterministic_guardrail"]
            self.assertGreaterEqual(
                len(guardrail_items),
                2,
                f"Expected stale_inventory + smtp_failures critical guardrails, got: {items}",
            )
            self.assertLessEqual(len(ai_items), 6, "AI items must be capped to at most 6")
            # All guardrail items appear BEFORE all non-guardrail items
            first_ai_idx = next(i for i, it in enumerate(items) if it.get("source") != "deterministic_guardrail")
            last_guard_idx = max(i for i, it in enumerate(items) if it.get("source") == "deterministic_guardrail")
            self.assertLess(last_guard_idx, first_ai_idx, "Guardrail items must precede AI items")

            # Verify allowlist sanitization on AI items
            by_id = {it["id"]: it for it in ai_items}
            self.assertEqual(by_id["ai_valid_overview"]["target_tab"], "overview")
            self.assertEqual(by_id["ai_valid_overview"]["target_element_id"], "atc-zero-results-panel")
            self.assertEqual(by_id["ai_fake_dom_id"]["target_tab"], "alerts")
            self.assertEqual(by_id["ai_fake_dom_id"]["target_element_id"], "")
            self.assertEqual(by_id["ai_fake_tab"]["target_tab"], "")
            self.assertEqual(by_id["ai_fake_tab"]["target_element_id"], "")

            # Verify counts match merged items exactly
            counts = briefing["counts"]
            self.assertEqual(counts["total"], len(items))
            self.assertEqual(counts["problem"], sum(1 for it in items if it["category"] == "problem"))
            self.assertEqual(counts["strength"], sum(1 for it in items if it["category"] == "strength"))
            self.assertEqual(counts["opportunity"], sum(1 for it in items if it["category"] == "opportunity"))
            self.assertEqual(counts["critical"], sum(1 for it in items if it["severity"] == "critical"))

            # 4. De-duplication: when LLM already includes critical item for atc-system-health-panel, no duplicate is added
            clock.advance(20)
            llm_with_critical = _sample_llm_briefing(
                items=[
                    {
                        "id": "ai_stale_sync_covered",
                        "category": "problem",
                        "severity": "critical",
                        "title_he": "המלאי לא מסונכרן",
                        "title_en": "Inventory sync stale",
                        "body_he": "אין סנכרון עדכני",
                        "body_en": "No recent sync",
                        "action_he": "סנכרנו מלאי",
                        "action_en": "Run sync",
                        "metric_badge": "Stale",
                        "target_tab": "audience",
                        "target_element_id": "atc-system-health-panel",
                    }
                ],
                top_priority_action={"title_he": "  ", "title_en": "", "action_he": "", "action_en": ""},
                campaign_idea={
                    "title_he": "",
                    "title_en": " ",
                    "rationale_he": "",
                    "rationale_en": "",
                    "suggested_hook_he": "",
                    "suggested_campaign_type": "",
                },
            )
            svc_dedup = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=lambda *a: (200, _wrap_gemini_json(llm_with_critical)),
                now_fn=clock.now,
                monotonic_fn=clock.monotonic,
            )
            r_dedup = svc_dedup.generate_ai_briefing({"range": "30d", "exclude_admin": "1"}, force=True)
            b_dedup = r_dedup["briefing"]

            # Empty optional blocks normalized to None
            self.assertIsNone(b_dedup["top_priority_action"])
            self.assertIsNone(b_dedup["campaign_idea"])

            # Only one critical item targeting atc-system-health-panel (no duplicate stale_inventory)
            health_crit = [
                it
                for it in b_dedup["items"]
                if it["severity"] == "critical" and it["target_element_id"] == "atc-system-health-panel"
            ]
            self.assertEqual(len(health_crit), 1, f"Duplicate stale_inventory guardrail found: {b_dedup['items']}")
            # While uncovered critical smtp_failures IS still merged
            smtp_crit = [
                it
                for it in b_dedup["items"]
                if it.get("source") == "deterministic_guardrail"
                and it["target_element_id"] == "atc-alerts-smtp-panel"
            ]
            self.assertEqual(len(smtp_crit), 1, "Uncovered deterministic critical alert must still be merged")

    def test_cache_tables_count_isolation_staleness_cooldown_single_flight_and_invalidation(self) -> None:
        """Verify tables_count==24, hidden cache keys, 6h stale, 10s cooldown, force, single-flight lock, and reset/settings invalidation."""
        from backend.app.ai_briefing_service import AIBriefingService

        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="cache-test-key")
        ):
            db_path = Path(tmpdir) / "cache_test.db"
            client = VacationPlannerTestClient(db_path=db_path)
            _seed_rich_analytics_db(client, fresh_inventory=True)
            admin_sess = _login_user(client, ADMIN_EMAIL)
            csrf_hdr = {"X-CSRF-Token": admin_sess["csrf_token"]}

            # 1. Hard invariant: tables_count == 24 and schema files remain byte-identical
            self.assertEqual(client.router.repository.get_health_status()["tables_count"], 24)
            s1 = (REPO_ROOT / "backend/app/storage_cache/schema.sql").read_bytes()
            s2 = (REPO_ROOT / "backend/app/db/schema.sql").read_bytes()
            self.assertEqual(s1, s2, "schema.sql files must remain byte-for-byte identical")

            clock = _FakeClock()
            call_counter = {"count": 0}

            def counting_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                call_counter["count"] += 1
                return 200, _wrap_gemini_json(
                    _sample_llm_briefing(headline_he=f"תדריך מספר {call_counter['count']}")
                )

            client.router.ai_briefing_service = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=counting_http,
                now_fn=clock.now,
                monotonic_fn=clock.monotonic,
            )

            # 2. Initial GET (Overview load) -> 0 LLM calls, cached=False, briefing=None, is_stale=True
            r_get0 = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            self.assertEqual(r_get0.status_code, 200, r_get0.text)
            self.assertIn("no-store", r_get0.headers.get("Cache-Control", ""))
            self.assertIn("private", r_get0.headers.get("Cache-Control", ""))
            self.assertIn("Cookie", r_get0.headers.get("Vary", ""))
            d0 = r_get0.json()
            self.assertFalse(d0["cached"])
            self.assertTrue(d0["is_stale"])
            self.assertIsNone(d0["briefing"])
            self.assertEqual(d0["cache_key"], "ai_briefing_cache:7d:1")
            self.assertEqual(call_counter["count"], 0)

            # 3. First POST -> generates and caches in app_admin_settings
            r_post1 = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "7d", "exclude_admin": True, "force": False},
                headers=csrf_hdr,
            )
            self.assertEqual(r_post1.status_code, 200, r_post1.text)
            p1 = r_post1.json()
            self.assertFalse(p1["cached"])
            self.assertTrue(p1["regenerated"])
            self.assertFalse(p1["cooldown_active"])
            self.assertEqual(p1["cooldown_remaining_seconds"], 0)
            self.assertFalse(p1["is_stale"])
            self.assertEqual(p1["briefing"]["executive_headline_he"], "תדריך מספר 1")
            self.assertEqual(call_counter["count"], 1)

            # Verify stored in app_admin_settings AND never leaked via get_admin_settings() or GET /api/v1/admin/settings
            with client.router.repository.connection() as conn:
                raw_keys = [
                    r["key"]
                    for r in conn.execute(
                        "SELECT key FROM app_admin_settings WHERE key LIKE 'ai_briefing_cache:%'"
                    ).fetchall()
                ]
            self.assertIn("ai_briefing_cache:7d:1", raw_keys)
            repo_settings = client.router.repository.get_admin_settings()
            self.assertFalse(
                any(k.startswith("ai_briefing_cache:") for k in repo_settings),
                f"ai_briefing_cache:* leaked into get_admin_settings(): {list(repo_settings.keys())}",
            )
            r_settings = client.get("/api/v1/admin/settings")
            self.assertEqual(r_settings.status_code, 200)
            self.assertNotIn("ai_briefing_cache", r_settings.text)

            # Subsequent GET hits cache with 0 new LLM calls
            r_get1 = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            self.assertEqual(r_get1.status_code, 200)
            self.assertTrue(r_get1.json()["cached"])
            self.assertFalse(r_get1.json()["is_stale"])
            self.assertEqual(call_counter["count"], 1)

            # 4. Cooldown (< 10s): BOTH force=False AND force=True return cached with cooldown_active=True
            clock.advance(3)
            for force_flag in (False, True):
                r_cd = client.post(
                    "/api/v1/admin/analytics/briefing/ai",
                    json={"range": "7d", "exclude_admin": True, "force": force_flag},
                    headers=csrf_hdr,
                )
                self.assertEqual(r_cd.status_code, 200)
                d_cd = r_cd.json()
                self.assertTrue(d_cd["cached"], f"Expected cached=True during cooldown (force={force_flag})")
                self.assertFalse(d_cd["regenerated"])
                self.assertTrue(d_cd["cooldown_active"])
                self.assertGreaterEqual(d_cd["cooldown_remaining_seconds"], 1)
                self.assertLessEqual(d_cd["cooldown_remaining_seconds"], 10)
                self.assertFalse(d_cd["is_stale"])
            self.assertEqual(call_counter["count"], 1, "No LLM calls allowed during 10s cooldown")

            # 5. Fresh non-cooldown (10s <= age < 6h): force=False returns cache; force=True regenerates
            clock.advance(120)
            r_fresh = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "7d", "exclude_admin": True, "force": False},
                headers=csrf_hdr,
            )
            self.assertEqual(r_fresh.status_code, 200)
            d_fresh = r_fresh.json()
            self.assertTrue(d_fresh["cached"])
            self.assertFalse(d_fresh["regenerated"])
            self.assertFalse(d_fresh["cooldown_active"])
            self.assertEqual(d_fresh["cooldown_remaining_seconds"], 0)
            self.assertEqual(call_counter["count"], 1)

            r_force = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "7d", "exclude_admin": True, "force": True},
                headers=csrf_hdr,
            )
            self.assertEqual(r_force.status_code, 200)
            d_force = r_force.json()
            self.assertFalse(d_force["cached"])
            self.assertTrue(d_force["regenerated"])
            self.assertEqual(d_force["briefing"]["executive_headline_he"], "תדריך מספר 2")
            self.assertEqual(call_counter["count"], 2)

            # 6. Stale (> 6h): GET reports is_stale=True, POST force=False regenerates
            clock.advance(6 * 3600 + 60)
            r_stale_get = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            self.assertTrue(r_stale_get.json()["cached"])
            self.assertTrue(r_stale_get.json()["is_stale"])

            r_stale_post = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "7d", "exclude_admin": True, "force": False},
                headers=csrf_hdr,
            )
            self.assertEqual(r_stale_post.status_code, 200)
            self.assertTrue(r_stale_post.json()["regenerated"])
            self.assertFalse(r_stale_post.json()["is_stale"])
            self.assertEqual(call_counter["count"], 3)

            # 7. Cache invalidation on POST /api/v1/admin/analytics/reset
            r_reset = client.post("/api/v1/admin/analytics/reset", json={"mode": "all"}, headers=csrf_hdr)
            self.assertEqual(r_reset.status_code, 200, r_reset.text)
            r_after_reset = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            self.assertFalse(r_after_reset.json()["cached"])
            self.assertIsNone(r_after_reset.json()["briefing"])

            # 8. Cache invalidation on PUT /api/v1/admin/settings when analytics_extra_excluded_emails changes
            clock.advance(30)
            r_repop = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "7d", "exclude_admin": True, "force": False},
                headers=csrf_hdr,
            )
            self.assertTrue(r_repop.json()["regenerated"])
            self.assertTrue(
                client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1").json()["cached"]
            )

            r_put_excl = client.put(
                "/api/v1/admin/settings",
                json={"analytics_extra_excluded_emails": ["qa-exclude@example.com"]},
                headers=csrf_hdr,
            )
            self.assertEqual(r_put_excl.status_code, 200, r_put_excl.text)
            self.assertNotIn("ai_briefing_cache", r_put_excl.text)
            r_after_excl = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            self.assertFalse(
                r_after_excl.json()["cached"],
                "Updating analytics_extra_excluded_emails must clear ai_briefing_cache:*",
            )

            # 9. Single-flight per-key lock: 2 concurrent requests for same cache_key invoke LLM only ONCE
            sf_entered = threading.Event()
            sf_release = threading.Event()
            sf_calls = {"same_key": 0}
            sf_lock = threading.Lock()

            def blocking_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                with sf_lock:
                    sf_calls["same_key"] += 1
                sf_entered.set()
                sf_release.wait(timeout=3.0)
                return 200, _wrap_gemini_json(_sample_llm_briefing(headline_he="תדריך סינגל-פלייט"))

            sf_svc = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=blocking_http,
                now_fn=clock.now,
                monotonic_fn=clock.monotonic,
            )

            results: list[dict] = []
            errors: list[BaseException] = []

            def worker() -> None:
                try:
                    results.append(sf_svc.generate_ai_briefing({"range": "30d", "exclude_admin": "1"}, force=False))
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            t1 = threading.Thread(target=worker)
            t2 = threading.Thread(target=worker)
            t1.start()
            self.assertTrue(sf_entered.wait(timeout=3.0), "First single-flight worker did not reach LLM call")
            t2.start()
            # Give t2 a moment to contend on the per-key lock before releasing t1
            threading.Event().wait(0.08)
            sf_release.set()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

            self.assertEqual(errors, [])
            self.assertEqual(len(results), 2)
            self.assertEqual(
                sf_calls["same_key"],
                1,
                f"Single-flight lock failed: expected 1 LLM call for parallel same-key POSTs, got {sf_calls['same_key']}",
            )
            regen_flags = sorted(bool(r["regenerated"]) for r in results)
            self.assertEqual(regen_flags, [False, True])

    def test_auth_csrf_validation_legacy_briefing_and_graceful_fallback(self) -> None:
        """Verify 401/403/422 guards, legacy GET /briefing preservation, and non-clobbering fallback."""
        from backend.app.ai_briefing_service import AIBriefingService

        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="fallback-secret-key-xyz")
        ):
            db_path = Path(tmpdir) / "auth_fallback.db"
            guest = VacationPlannerTestClient(db_path=db_path)
            regular = VacationPlannerTestClient(db_path=db_path)
            admin = VacationPlannerTestClient(db_path=db_path)
            _seed_rich_analytics_db(admin, fresh_inventory=True)

            reg_sess = _login_user(regular, REGULAR_EMAIL)
            adm_sess = _login_user(admin, ADMIN_EMAIL)
            adm_csrf = {"X-CSRF-Token": adm_sess["csrf_token"]}
            reg_csrf = {"X-CSRF-Token": reg_sess["csrf_token"]}

            # 1. Guest -> 401; Regular user -> 403; Admin missing/bad CSRF on POST -> 403
            self.assertEqual(guest.get("/api/v1/admin/analytics/briefing/ai").status_code, 401)
            self.assertEqual(guest.post("/api/v1/admin/analytics/briefing/ai", json={}).status_code, 401)
            self.assertEqual(regular.get("/api/v1/admin/analytics/briefing/ai").status_code, 403)
            self.assertEqual(
                regular.post("/api/v1/admin/analytics/briefing/ai", json={}, headers=reg_csrf).status_code,
                403,
            )
            self.assertEqual(admin.post("/api/v1/admin/analytics/briefing/ai", json={}).status_code, 403)
            self.assertEqual(
                admin.post(
                    "/api/v1/admin/analytics/briefing/ai",
                    json={},
                    headers={"X-CSRF-Token": "wrong-csrf-token"},
                ).status_code,
                403,
            )

            # 2. 422 validation checks (invalid range, non-dict body, non-bool force)
            self.assertEqual(admin.get("/api/v1/admin/analytics/briefing/ai?range=999d").status_code, 422)
            for bad_body in (
                ["not", "a", "dict"],
                "not-a-dict",
                {"range": "7d", "force": "yes"},
                {"range": "7d", "force": 1},
                {"range": "999d", "force": False},
            ):
                r_bad = admin.post(
                    "/api/v1/admin/analytics/briefing/ai",
                    json=bad_body,  # type: ignore[arg-type]
                    headers=adm_csrf,
                )
                self.assertEqual(r_bad.status_code, 422, f"Expected 422 for body {bad_body!r}, got {r_bad.status_code}")

            # 3. Legacy deterministic GET /api/v1/admin/analytics/briefing remains intact
            r_legacy = admin.get("/api/v1/admin/analytics/briefing?range=30d&exclude_admin=1")
            self.assertEqual(r_legacy.status_code, 200, r_legacy.text)
            leg_data = r_legacy.json()
            for req_key in ("items", "counts", "has_sufficient_data", "sample_stats"):
                self.assertIn(req_key, leg_data)

            # 4. Seed a valid cached AI briefing first so we prove fallback NEVER clobbers valid cache
            clock = _FakeClock()
            mode = {"behavior": "ok"}

            def flaky_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                b = mode["behavior"]
                if b == "ok":
                    return 200, _wrap_gemini_json(_sample_llm_briefing(headline_he="תדריך AI תקין שמור"))
                if b == "timeout":
                    raise TimeoutError("timed out calling fallback-secret-key-xyz")
                if b == "http_500":
                    return 500, '{"error":"upstream failure with fallback-secret-key-xyz"}'
                if b == "auth_403":
                    return 403, '{"error":"permission denied fallback-secret-key-xyz"}'
                if b == "broken_json":
                    return 200, '{"candidates":[{"content":{"parts":[{"text":"{not valid json"}]}}]}'
                raise RuntimeError("unexpected mode")

            admin.router.ai_briefing_service = AIBriefingService(
                admin.router.repository,
                admin.router.analytics_service,
                admin.router.demand_heatmap_service,
                http_request_fn=flaky_http,
                now_fn=clock.now,
                monotonic_fn=clock.monotonic,
            )

            r_seed = admin.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "30d", "exclude_admin": True, "force": True},
                headers=adm_csrf,
            )
            self.assertEqual(r_seed.status_code, 200)
            self.assertEqual(r_seed.json()["briefing"]["source"], "ai")

            # Advance past cooldown so force=True attempts LLM call and hits each failure mode
            failure_cases = (
                ("timeout", "timeout"),
                ("http_500", "provider_http_error"),
                ("auth_403", "auth_error"),
                ("broken_json", "invalid_response"),
            )
            for behavior_name, expected_reason in failure_cases:
                clock.advance(20)
                mode["behavior"] = behavior_name
                r_fb = admin.post(
                    "/api/v1/admin/analytics/briefing/ai",
                    json={"range": "30d", "exclude_admin": True, "force": True},
                    headers=adm_csrf,
                )
                self.assertEqual(r_fb.status_code, 200, f"Fallback must return HTTP 200 for {behavior_name}")
                self.assertNotIn("fallback-secret-key-xyz", r_fb.text, "Secret leaked in fallback response!")
                fb = r_fb.json()
                self.assertEqual(fb["status"], "ok")
                self.assertFalse(fb["cached"])
                self.assertFalse(fb["regenerated"])
                self.assertFalse(fb["cooldown_active"])
                self.assertEqual(fb["cooldown_remaining_seconds"], 0)
                self.assertTrue(fb["is_stale"])
                self.assertEqual(fb["briefing"]["source"], "deterministic_fallback")
                self.assertTrue(fb["briefing"]["is_fallback"])
                self.assertEqual(fb["briefing"]["fallback_reason"], expected_reason)
                self.assertIsNone(fb["briefing"]["campaign_idea"])
                self.assertIsInstance(fb["briefing"]["items"], list)

                # Prior valid AI cache MUST remain intact!
                r_still_cached = admin.get("/api/v1/admin/analytics/briefing/ai?range=30d&exclude_admin=1")
                self.assertEqual(r_still_cached.status_code, 200)
                sc = r_still_cached.json()
                self.assertTrue(sc["cached"])
                self.assertEqual(sc["briefing"]["source"], "ai")
                self.assertEqual(sc["briefing"]["executive_headline_he"], "תדריך AI תקין שמור")

            # Also test HTTPError raised directly from urllib.request.urlopen for BOTH 503 and 403
            # (with explicit invocation count so TypeError can never masquerade as provider_http_error)
            for http_code, expected_fb_reason in (
                (503, "provider_http_error"),
                (403, "auth_error"),
            ):
                url_err_calls = {"count": 0}

                def _make_fake_http_err(code: int, counter: dict[str, int]):
                    def _fake_http_err(req, *args, context=None, timeout=None, **kwargs):  # type: ignore[no-untyped-def]
                        counter["count"] += 1
                        raise urllib.error.HTTPError(
                            url="https://example.invalid",
                            code=code,
                            msg=f"HTTP {code}",
                            hdrs=None,  # type: ignore[arg-type]
                            fp=io.BytesIO(b"upstream error"),
                        )

                    return _fake_http_err

                with patch("urllib.request.urlopen", side_effect=_make_fake_http_err(http_code, url_err_calls)):
                    svc_url = AIBriefingService(
                        admin.router.repository,
                        admin.router.analytics_service,
                        admin.router.demand_heatmap_service,
                    )
                    r_url_fb = svc_url.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
                    self.assertEqual(
                        url_err_calls["count"],
                        1,
                        f"urlopen mock was not actually invoked for HTTP {http_code}",
                    )
                    self.assertEqual(r_url_fb["briefing"]["source"], "deterministic_fallback")
                    self.assertEqual(
                        r_url_fb["briefing"]["fallback_reason"],
                        expected_fb_reason,
                        f"HTTP {http_code} must map to {expected_fb_reason!r}, got {r_url_fb['briefing']['fallback_reason']!r}",
                    )

    def test_gate2_regressions_pii_lock_hygiene_cooldown_nonstring_and_glob(self) -> None:
        """Permanent Gate 2 regressions: IPv6/%40 PII bypass, metadata lock hygiene, post-LLM cooldown, non-string hook, and GLOB cache clear."""
        from backend.app.ai_briefing_service import AIBriefingService

        # --- 1. HIGH PII bypass: embedded IPv6 & percent-encoded email (%40) in UTM fields ---
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="gate2-pii-key")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "gate2_pii.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)
            today_iso = datetime.now(UTC).date().isoformat()
            now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            utm_meta = json.dumps(
                {
                    "path": "/",
                    "source": "client_js",
                    "utm_source": "client:2001:db8::99",
                    "utm_medium": "host:fe80::1:2:3",
                    "utm_campaign": "encoded.leak%40gmail.com",
                }
            )
            with client.router.repository.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO usage_events (
                        event_type, event_date, visitor_day_hash, is_authenticated,
                        is_zero_result, is_zero_bonus_seats, locale, viewport_bucket,
                        referrer_host, ua_family, metadata_json, created_at
                    ) VALUES (
                        'page_visit', ?, ?, 0, 0, 0, 'he', 'desktop',
                        'google.com', 'chrome', ?, ?
                    )
                    """,
                    (today_iso, "e" * 32, utm_meta, now_iso),
                )

            captured_prompt: list[str] = []

            def _capture_http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                captured_prompt.append(body.decode("utf-8"))
                return 200, _wrap_gemini_json(_sample_llm_briefing())

            svc_pii = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=_capture_http,
            )
            grounded = svc_pii.build_grounded_briefing_payload({"range": "30d", "exclude_admin": "1"})
            payload = grounded[0] if isinstance(grounded, tuple) else grounded
            payload_json = json.dumps(payload, ensure_ascii=False)

            res_pii = svc_pii.generate_ai_briefing({"range": "30d", "exclude_admin": "1"}, force=True)
            self.assertEqual(res_pii["briefing"]["source"], "ai")
            self.assertEqual(len(captured_prompt), 1)

            for leaked_token in (
                "2001:db8::99",
                "fe80::1:2:3",
                "encoded.leak%40gmail.com",
                "encoded.leak@gmail.com",
            ):
                self.assertNotIn(leaked_token, payload_json, f"PII bypass {leaked_token!r} leaked in payload")
                self.assertNotIn(leaked_token, captured_prompt[0], f"PII bypass {leaked_token!r} leaked in LLM prompt")
            self.assertIn("[REDACTED_IP]", payload_json, "Expected IPv6 addresses to be redacted to [REDACTED_IP]")

        # --- 2. P1 Lock Hygiene: slow Vertex metadata token refresh (0.35s) does NOT block concurrent GET ---
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="vertex", VERTEX_PROJECT_ID="", VERTEX_LOCATION="global")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "gate2_lock.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)
            adm_sess = _login_user(client, ADMIN_EMAIL)
            adm_csrf = {"X-CSRF-Token": adm_sess["csrf_token"]}

            token_started = threading.Event()

            def _slow_meta(url: str, timeout: float) -> tuple[int, str]:
                if "project-id" in url:
                    return 200, "family-trip-planner-514920"
                if "token" in url:
                    token_started.set()
                    time.sleep(0.35)
                    return 200, json.dumps(
                        {"access_token": "test-slow-meta-tok", "expires_in": 3600, "token_type": "Bearer"}
                    )
                return 404, "not found"

            client.router.ai_briefing_service = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=lambda *a: (200, _wrap_gemini_json(_sample_llm_briefing())),
                metadata_fetch_fn=_slow_meta,
            )

            # Prime project-id cache so concurrent GET exercises shared lock hygiene cleanly
            r_prime = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            self.assertEqual(r_prime.status_code, 200)
            self.assertTrue(r_prime.json()["ai_configured"])

            post_result: list[int] = []
            post_errors: list[BaseException] = []

            def _run_post() -> None:
                try:
                    r = client.post(
                        "/api/v1/admin/analytics/briefing/ai",
                        json={"range": "7d", "exclude_admin": True, "force": True},
                        headers=adm_csrf,
                    )
                    post_result.append(r.status_code)
                except BaseException as exc:  # pragma: no cover
                    post_errors.append(exc)

            t_post = threading.Thread(target=_run_post)
            t_post.start()
            self.assertTrue(token_started.wait(timeout=3.0), "POST did not enter metadata token refresh")

            t0 = time.monotonic()
            r_concurrent_get = client.get("/api/v1/admin/analytics/briefing/ai?range=7d&exclude_admin=1")
            elapsed_get = time.monotonic() - t0
            t_post.join(timeout=5.0)

            self.assertEqual(post_errors, [])
            self.assertEqual(post_result, [200])
            self.assertEqual(r_concurrent_get.status_code, 200)
            self.assertLess(
                elapsed_get,
                0.15,
                f"Concurrent GET blocked by metadata token refresh lock! elapsed={elapsed_get:.3f}s",
            )

        # --- 3. P1 generated_at_iso stamped AFTER _call_llm (+12s LLM call still triggers cooldown) ---
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="gate2-cd-key")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "gate2_cd.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)
            clock = _FakeClock()
            llm_calls = {"count": 0}

            def _slow_llm(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                llm_calls["count"] += 1
                clock.advance(12)  # Simulate a 12-second Gemini generation exceeding the 10s cooldown window
                return 200, _wrap_gemini_json(_sample_llm_briefing())

            svc_cd = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=_slow_llm,
                now_fn=clock.now,
                monotonic_fn=clock.monotonic,
            )

            r_first = svc_cd.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
            self.assertTrue(r_first["regenerated"])
            self.assertEqual(llm_calls["count"], 1)

            # Immediately afterwards (0s after completion), force=True MUST still hit cooldown!
            r_second = svc_cd.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
            self.assertTrue(r_second["cached"])
            self.assertFalse(r_second["regenerated"])
            self.assertTrue(
                r_second["cooldown_active"],
                "Cooldown must be measured from post-LLM generated_at, not pre-LLM timestamp",
            )
            self.assertEqual(llm_calls["count"], 1, "No extra LLM call allowed right after slow generation")

        # --- 4. LOW Non-string suggested_hook_he / suggested_campaign_type normalizes campaign_idea to None ---
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="gate2-nonstring-key")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "gate2_nonstring.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)
            bad_ci_payload = _sample_llm_briefing(
                campaign_idea={
                    "suggested_hook_he": 123456,  # type: ignore[dict-item]
                    "suggested_campaign_type": 999,  # type: ignore[dict-item]
                }
            )
            svc_ns = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=lambda *a: (200, _wrap_gemini_json(bad_ci_payload)),
            )
            r_ns = svc_ns.generate_ai_briefing({"range": "7d", "exclude_admin": "1"}, force=True)
            self.assertEqual(r_ns["briefing"]["source"], "ai")
            self.assertIsNone(
                r_ns["briefing"]["campaign_idea"],
                f"Non-string campaign_idea fields must normalize to None, got {r_ns['briefing']['campaign_idea']!r}",
            )

        # --- 5. P2 clear_ai_briefing_caches uses GLOB (does NOT delete aiXbriefing_cache:keep) ---
        with tempfile.TemporaryDirectory() as tmpdir:
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "gate2_glob.db")
            repo = client.router.repository
            repo.set_ai_briefing_cache("7d:1", {"source": "ai", "ok": True})
            with repo.connection() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO app_admin_settings (key, value_json, updated_at)
                    VALUES ('aiXbriefing_cache:keep', '{"keep":true}', datetime('now'))
                    """
                )
            deleted = repo.clear_ai_briefing_caches()
            self.assertEqual(deleted, 1)
            self.assertIsNone(repo.get_ai_briefing_cache("7d:1"))
            with repo.connection() as conn:
                kept = conn.execute(
                    "SELECT key, value_json FROM app_admin_settings WHERE key = 'aiXbriefing_cache:keep'"
                ).fetchone()
            self.assertIsNotNone(
                kept,
                "clear_ai_briefing_caches must use GLOB (or escaped LIKE) so '_' does not match 'X'",
            )

    def test_static_invariants_allowlist_dom_palette_insights_sw_and_deploy_scopes(self) -> None:
        """Verify TARGET_ALLOWLIST DOM coverage, zero 'insights'/coral, CSS border order, SW v39, and deploy scopes."""
        from backend.app.ai_briefing_service import TARGET_ALLOWLIST

        index_html = (REPO_ROOT / "frontend/index.html").read_text(encoding="utf-8")
        m6_js = (REPO_ROOT / "frontend/src/m6_features.js").read_text(encoding="utf-8")
        m6_css = (REPO_ROOT / "frontend/src/styles/m6_features.css").read_text(encoding="utf-8")
        app_css = (REPO_ROOT / "frontend/src/styles/app.css").read_text(encoding="utf-8")
        sw_js = (REPO_ROOT / "frontend/public/sw.js").read_text(encoding="utf-8")
        deploy_sh = (REPO_ROOT / "deploy_argolis_gcp.sh").read_text(encoding="utf-8")

        # 1. Zero 'insights' (case-insensitive) in frontend/index.html, m6_features.js, m6_features.css
        for fname, text in (
            ("frontend/index.html", index_html),
            ("frontend/src/m6_features.js", m6_js),
            ("frontend/src/styles/m6_features.css", m6_css),
        ):
            self.assertNotIn("insights", text.lower(), f"Forbidden 'insights' string found in {fname}")

        # 2. Zero forbidden coral (#F27D65 / rgba(242, 125, 101, ...)) or banned legacy palette tokens
        forbidden_color_re = re.compile(
            r"#1452A6|#0E3D7E|#F27D65|#062C3A|#0B5D69|#138D97|#0E7480|--thai-|rgba\(\s*242\s*,\s*125\s*,\s*101",
            re.IGNORECASE,
        )
        for fname, text in (
            ("frontend/index.html", index_html),
            ("frontend/src/styles/m6_features.css", m6_css),
            ("frontend/src/styles/app.css", app_css),
        ):
            m_bad = forbidden_color_re.search(text)
            if m_bad is not None:
                self.fail(f"Forbidden palette token {m_bad.group(0)!r} found in {fname}")

        # 3. border-color precedes border-inline-start-color on all 4 severity cards in m6_features.css
        for sev in ("critical", "warning", "positive", "opportunity"):
            block = _extract_brace_block(m6_css, rf"\.atc-briefing-card\.is-{sev}\s*\{{")
            self.assertIn("border-color:", block)
            self.assertIn("border-inline-start-color:", block)
            self.assertLess(
                block.index("border-color:"),
                block.index("border-inline-start-color:"),
                f".atc-briefing-card.is-{sev} must declare border-color BEFORE border-inline-start-color",
            )

        # 4. Every DOM ID in TARGET_ALLOWLIST exists in frontend/src/m6_features.js
        self.assertEqual(set(TARGET_ALLOWLIST.keys()), {"overview", "alerts", "audience", "mailing", "settings"})
        for tab_name, elem_ids in TARGET_ALLOWLIST.items():
            self.assertTrue(len(elem_ids) > 0, f"TARGET_ALLOWLIST[{tab_name!r}] must not be empty")
            for eid in elem_ids:
                has_id = (f'id="{eid}"' in m6_js) or (f"id='{eid}'" in m6_js)
                self.assertTrue(
                    has_id,
                    f"TARGET_ALLOWLIST[{tab_name!r}] contains DOM ID {eid!r} not found in frontend/src/m6_features.js",
                )

        # 5. Service Worker bumped to v40
        self.assertIn("const CACHE_NAME = 'family-vacation-planner-v40';", sw_js)

        # 6. deploy_argolis_gcp.sh includes cloud-platform scope for Vertex AI on GCE VM
        self.assertIn("--scopes=https://www.googleapis.com/auth/cloud-platform", deploy_sh)

        # 7. Gate 2 P1 mobile CSS invariant: @media (max-width: 640px) sets flex: 0 1 auto on all 4 AI copy containers
        mobile_blocks = [
            _extract_brace_block(m6_css[m.start() :], r"@media\s*\(\s*max-width\s*:\s*640px\s*\)\s*\{")
            for m in re.finditer(r"@media\s*\(\s*max-width\s*:\s*640px\s*\)\s*\{", m6_css)
        ]
        self.assertTrue(mobile_blocks, "Missing @media (max-width: 640px) block in m6_features.css")
        required_mobile_flex_selectors = (
            ".atc-briefing-header-copy",
            ".atc-ai-priority-body",
            ".atc-ai-fallback-copy",
            ".atc-ai-campaign-copy",
        )
        matched_selectors: set[str] = set()
        for mb in mobile_blocks:
            inner = mb[1:-1]
            for rule_m in re.finditer(r"([^{}]+)\{([^{}]*)\}", inner):
                sel_part = rule_m.group(1)
                decl_part = re.sub(r"\s+", " ", rule_m.group(2)).lower()
                if "flex: 0 1 auto" in decl_part:
                    for req_sel in required_mobile_flex_selectors:
                        if req_sel in sel_part:
                            matched_selectors.add(req_sel)
        missing_mobile_flex = sorted(set(required_mobile_flex_selectors) - matched_selectors)
        self.assertEqual(
            missing_mobile_flex,
            [],
            f"Missing 'flex: 0 1 auto' inside @media (max-width: 640px) for selectors: {missing_mobile_flex}",
        )

    def test_gemini3_thinking_level_high_timeout_and_thought_part_filtering(self) -> None:
        from backend.app.ai_briefing_service import AIBriefingService, DEFAULT_TIMEOUT_SECONDS

        self.assertGreaterEqual(DEFAULT_TIMEOUT_SECONDS, 120.0)
        body_g3 = json.loads(
            AIBriefingService._build_llm_request_body({"range": "30d"}, model="gemini-3.8-flash").decode("utf-8")
        )
        gen3 = body_g3["generationConfig"]
        self.assertEqual(gen3["thinkingConfig"], {"thinkingLevel": "HIGH"})
        self.assertEqual(gen3["maxOutputTokens"], 32768)
        self.assertEqual(gen3["temperature"], 1.0)

        # Older non-3/4 models should not receive thinkingLevel
        body_g2 = json.loads(
            AIBriefingService._build_llm_request_body({"range": "30d"}, model="gemini-2.5-flash").decode("utf-8")
        )
        self.assertNotIn("thinkingConfig", body_g2["generationConfig"])

        # Thought parts with {"thought": true, "text": "..."} must be skipped before JSON parsing
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "thought_filter.db"
            client = VacationPlannerTestClient(db_path=db_path)
            ai_svc = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                http_request_fn=lambda url, hdrs, body, timeout: (
                    200,
                    json.dumps(
                        {
                            "candidates": [
                                {
                                    "content": {
                                        "role": "model",
                                        "parts": [
                                            {"thought": True, "text": "Internal reasoning trace..."},
                                            {"text": '{"executive_headline_he":"תקציר","items":[]}'},
                                        ],
                                    }
                                }
                            ]
                        },
                        ensure_ascii=False,
                    ),
                ),
                metadata_fetch_fn=lambda url, timeout: (
                    (200, json.dumps({"access_token": "test-tok", "expires_in": 3600}))
                    if "token" in url
                    else (200, "family-trip-planner-514920")
                ),
            )
            with _EnvCtx({"AI_PROVIDER": "vertex", "VERTEX_PROJECT_ID": "family-trip-planner-514920"}):
                cfg = ai_svc.resolve_provider_config()
                parsed = ai_svc._call_llm(cfg, {"range": "30d"})
                self.assertEqual(parsed["executive_headline_he"], "תקציר")

    def test_background_briefing_returns_202_and_persists_when_worker_finishes(self) -> None:
        from backend.app.ai_briefing_service import AIBriefingService

        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="bg-test-key")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "bg_briefing.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)
            adm_sess = _login_user(client, ADMIN_EMAIL)
            adm_csrf = {"X-CSRF-Token": adm_sess["csrf_token"]}

            worker_entered = threading.Event()
            allow_finish = threading.Event()
            llm_calls = {"count": 0}

            def _blocking_llm(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, str]:
                llm_calls["count"] += 1
                worker_entered.set()
                allow_finish.wait(timeout=5.0)
                return 200, _wrap_gemini_json(_sample_llm_briefing())

            client.router.ai_briefing_service = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
                http_request_fn=_blocking_llm,
            )

            # Invalid non-bool background flag must return 422
            r_bad = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "30d", "exclude_admin": True, "background": "yes"},
                headers=adm_csrf,
            )
            self.assertEqual(r_bad.status_code, 422)
            self.assertEqual(r_bad.json()["error"], "invalid_background_flag")

            # Start background job -> immediate 202 with in_progress=True
            t0 = time.monotonic()
            r_start = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "30d", "exclude_admin": True, "force": True, "background": True},
                headers=adm_csrf,
            )
            self.assertLess(time.monotonic() - t0, 1.0, "Background POST must not block on LLM I/O")
            self.assertEqual(r_start.status_code, 202)
            body_start = r_start.json()
            self.assertTrue(body_start["in_progress"])
            self.assertEqual(body_start["status"], "generating")
            self.assertTrue(worker_entered.wait(timeout=3.0), "Background worker thread did not start")

            # Duplicate background POST while in progress deduplicates (no second LLM call)
            r_dup = client.post(
                "/api/v1/admin/analytics/briefing/ai",
                json={"range": "30d", "exclude_admin": True, "force": True, "background": True},
                headers=adm_csrf,
            )
            self.assertEqual(r_dup.status_code, 202)
            self.assertTrue(r_dup.json()["in_progress"])

            # GET while running reports in_progress=True
            r_mid = client.get("/api/v1/admin/analytics/briefing/ai?range=30d&exclude_admin=1")
            self.assertEqual(r_mid.status_code, 200)
            self.assertTrue(r_mid.json()["in_progress"])
            self.assertEqual(r_mid.json()["status"], "generating")

            # Release worker and poll GET until finished
            allow_finish.set()
            final_body = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                r_poll = client.get("/api/v1/admin/analytics/briefing/ai?range=30d&exclude_admin=1")
                self.assertEqual(r_poll.status_code, 200)
                cand = r_poll.json()
                if not cand.get("in_progress"):
                    final_body = cand
                    break
                time.sleep(0.05)

            self.assertIsNotNone(final_body, "Background job did not complete in time")
            self.assertFalse(final_body["in_progress"])
            self.assertTrue(final_body["cached"])
            self.assertEqual(final_body["briefing"]["source"], "ai")
            self.assertFalse(final_body["briefing"]["is_fallback"])
            self.assertEqual(llm_calls["count"], 1)

    def test_funnel_redesign_ux_reality_prompt_and_grounded_funnel_blocks(self) -> None:
        """Verify PRODUCT UX REALITY grounding in system instruction and funnel diagnostic blocks in Gemini payload."""
        from backend.app.ai_briefing_service import AIBriefingService, _build_system_instruction

        # 1. System instruction includes all PRODUCT UX REALITY grounding statements
        sys_inst = _build_system_instruction()
        sys_lower = sys_inst.lower()
        for required_phrase in (
            "PRODUCT UX REALITY",
            "open_proposal",
            "booking_modal",
            "booking_guide",
            "direct_book",
            "favorite",
            "share_modal",
            "oneway_alert",
            "12%+",
            "search_with_bonus_to_action_pct",
            "booking_handoff_to_elal_pct",
            "direct_elal_without_search_visitors",
            "searchers_only_zero_bonus",
            "alert_created",
            "zero_bonus_rescued_to_alert",
            "/?view=hunter",
            "GOOGLE_FLIGHTS",
        ):
            self.assertIn(
                required_phrase,
                sys_inst,
                f"System instruction missing PRODUCT UX REALITY token {required_phrase!r}",
            )
        self.assertIn("fully open", sys_lower)
        self.assertIn("deep-link", sys_lower)
        self.assertIn("booking bridge", sys_lower)

        # Verify the system instruction is actually embedded in the outgoing LLM request payload
        llm_body = json.loads(
            AIBriefingService._build_llm_request_body({"range": "30d"}, model="gemini-3.8-flash").decode("utf-8")
        )
        sent_sys_text = "".join(
            part.get("text", "")
            for part in llm_body.get("systemInstruction", {}).get("parts", [])
            if isinstance(part, dict)
        )
        self.assertIn("PRODUCT UX REALITY", sent_sys_text)
        self.assertIn("booking_handoff_to_elal_pct", sent_sys_text)

        # 2. Grounded payload passes search_quality, intent_breakdown, and handoff_conversion cleanly with zero PII
        with tempfile.TemporaryDirectory() as tmpdir, _EnvCtx(
            _base_env(AI_PROVIDER="aistudio", GEMINI_API_KEY="funnel-grounding-key")
        ):
            client = VacationPlannerTestClient(db_path=Path(tmpdir) / "funnel_grounding.db")
            _seed_rich_analytics_db(client, fresh_inventory=True)

            svc = AIBriefingService(
                client.router.repository,
                client.router.analytics_service,
                client.router.demand_heatmap_service,
            )
            grounded = svc.build_grounded_briefing_payload({"range": "30d", "exclude_admin": "1"})
            payload = grounded[0] if isinstance(grounded, tuple) else grounded
            funnel_sec = payload["funnel"]

            for block_key in ("search_quality", "intent_breakdown", "handoff_conversion"):
                self.assertIn(block_key, funnel_sec, f"Grounded payload['funnel'] missing {block_key!r}")
                self.assertIsInstance(funnel_sec[block_key], dict)

            for sq_key in (
                "searchers_with_bonus_results",
                "searchers_only_zero_bonus",
                "bonus_result_searcher_pct",
                "zero_bonus_rescued_to_alert",
                "zero_bonus_rescue_pct",
            ):
                self.assertIn(sq_key, funnel_sec["search_quality"])

            for ib_key in (
                "booking_handoff_visitors",
                "favorites_visitors",
                "alerts_visitors",
                "share_visitors",
            ):
                self.assertIn(ib_key, funnel_sec["intent_breakdown"])

            for hc_key in (
                "search_with_bonus_action_visitors",
                "search_with_bonus_to_action_pct",
                "booking_handoff_elal_visitors",
                "booking_handoff_to_elal_pct",
                "direct_elal_without_search_visitors",
            ):
                self.assertIn(hc_key, funnel_sec["handoff_conversion"])

            leaked_keys = sorted(_walk_keys(funnel_sec) & FORBIDDEN_PII_KEYS)
            self.assertEqual(leaked_keys, [], f"Forbidden PII keys leaked in funnel payload: {leaked_keys}")

            # 3. Graceful fallback to empty dicts when get_funnel() omits the 3 diagnostic blocks
            orig_get_funnel = client.router.analytics_service.get_funnel

            def _legacy_funnel_stub(params: dict) -> dict:
                base = dict(orig_get_funnel(params))
                base.pop("search_quality", None)
                base.pop("intent_breakdown", None)
                base.pop("handoff_conversion", None)
                return base

            client.router.analytics_service.get_funnel = _legacy_funnel_stub  # type: ignore[method-assign]
            try:
                grounded_legacy = svc.build_grounded_briefing_payload({"range": "30d", "exclude_admin": "1"})
                legacy_payload = grounded_legacy[0] if isinstance(grounded_legacy, tuple) else grounded_legacy
                self.assertEqual(legacy_payload["funnel"]["search_quality"], {})
                self.assertEqual(legacy_payload["funnel"]["intent_breakdown"], {})
                self.assertEqual(legacy_payload["funnel"]["handoff_conversion"], {})

                # 4. Gate 2 defensive normalization: get_funnel() returning None, non-dict, or non-dict diagnostic blocks
                malformed_funnel_cases = [
                    ("none_funnel", None),
                    ("non_dict_funnel", "bad"),
                    (
                        "malformed_blocks",
                        {
                            "search_quality": None,
                            "intent_breakdown": "bad",
                            "handoff_conversion": [],
                        },
                    ),
                ]
                for case_name, bad_ret in malformed_funnel_cases:
                    client.router.analytics_service.get_funnel = lambda _params, _ret=bad_ret: _ret  # type: ignore[method-assign]
                    res_bad = svc.build_grounded_briefing_payload({"range": "30d", "exclude_admin": "1"})
                    bad_payload = res_bad[0] if isinstance(res_bad, tuple) else res_bad
                    self.assertEqual(
                        bad_payload["funnel"]["search_quality"],
                        {},
                        f"{case_name}: expected search_quality normalized to {{}}",
                    )
                    self.assertEqual(
                        bad_payload["funnel"]["intent_breakdown"],
                        {},
                        f"{case_name}: expected intent_breakdown normalized to {{}}",
                    )
                    self.assertEqual(
                        bad_payload["funnel"]["handoff_conversion"],
                        {},
                        f"{case_name}: expected handoff_conversion normalized to {{}}",
                    )
            finally:
                client.router.analytics_service.get_funnel = orig_get_funnel  # type: ignore[method-assign]


if __name__ == "__main__":
    unittest.main()

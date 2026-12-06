"""Browser E2E test verifying alert menu badges only show actual unseen matches (HITs),
never raw active alert counts when zero matches exist."""

from __future__ import annotations

import json

from tests.e2e.m7_upgrade.harness import (
    CLEAN_DEP,
    CLEAN_RET,
    ChromeCDPSession,
    M7TestEnv,
    toggle_locale_via_ui,
)


def _wait_boot(browser: ChromeCDPSession, email: str) -> None:
    browser.wait_until(
        f"Boolean(document.querySelector('#header-account-email, #auth-user-email')?.textContent?.includes({json.dumps(email)}))",
        f"authenticated user {email} loaded",
        timeout_ms=12000,
    )
    browser.pump(350)


def test_alert_menu_badges_hide_active_count_and_show_only_unseen_hits() -> None:
    with M7TestEnv() as env:
        user, _ = env.make_user_client("badge.honest@gmail.com")
        env.clear_all_bonus_rows()
        base_url, _ = env.start_live_server()

        # 1. Create 1 active alert with ZERO matching bonus flights (activeCount=1, unseen=0)
        create_resp = user.post(
            "/api/v1/alerts",
            json={
                "alert_name": "מעקב רומא",
                "destination_iatas": ["FCO"],
                "date_selection_mode": "SPECIFIC_DATES",
                "window_start_date": CLEAN_DEP,
                "window_end_date": CLEAN_RET,
                "min_trip_nights": 5,
                "max_trip_nights": 8,
                "notify_email": False,
            },
        )
        assert create_resp.status_code == 201, create_resp.text

        with ChromeCDPSession(width=1440, height=900) as browser:
            browser.inject_session_cookie(base_url, user)
            browser.navigate(f"{base_url}/")
            _wait_boot(browser, "badge.honest@gmail.com")

            # Open desktop menu and confirm NO misleading "1" badge is shown
            browser.real_click("#btn-desktop-menu", after_ms=180)
            no_hit = browser.eval(
                """
                (() => {
                  const ids = [
                    'm6-menu-alerts-badge',
                    'm6-nav-hunter-badge',
                    'm6-mobile-more-alerts-badge',
                    'm6-account-nav-badge'
                  ];
                  const out = {};
                  ids.forEach((id) => {
                    const el = document.getElementById(id);
                    out[id] = {
                      hidden: Boolean(el && el.hidden),
                      vis: window.__fvpTest.vis('#' + id),
                      isUnseen: Boolean(el && el.classList.contains('is-unseen'))
                    };
                  });
                  return out;
                })()
                """
            )
            for badge_id, info in no_hit.items():
                assert info["hidden"] is True and info["vis"] is False and info["isUnseen"] is False, (
                    f"Badge {badge_id} must stay hidden when activeCount=1 and unseen=0: {info}"
                )

            # 2. Seed matching bonus seats & trigger alert evaluation -> unseen HIT appears
            st, body = env.http_post_json(
                "/api/v1/elal-bonus/sync",
                {
                    "origin": "TLV",
                    "destinations": ["FCO"],
                    "start_date": CLEAN_DEP,
                    "end_date": CLEAN_RET,
                    "rbd_payload": [
                        env.flight_row("FCO", CLEAN_DEP, "OUTBOUND", economy_seats=2),
                        env.flight_row("FCO", CLEAN_RET, "INBOUND", economy_seats=2),
                    ],
                },
            )
            assert st == 200, body
            chk = user.post("/api/v1/alerts/check", json={})
            assert chk.status_code == 200, chk.text

            browser.navigate(f"{base_url}/")
            _wait_boot(browser, "badge.honest@gmail.com")
            browser.real_click("#btn-desktop-menu", after_ms=180)

            with_hit = browser.eval(
                """
                (() => {
                  const menuBadge = document.getElementById('m6-menu-alerts-badge');
                  const acctBadge = document.getElementById('m6-account-nav-badge');
                  return {
                    menuVis: window.__fvpTest.vis('#m6-menu-alerts-badge'),
                    menuUnseen: Boolean(menuBadge && menuBadge.classList.contains('is-unseen')),
                    menuText: (menuBadge?.textContent || '').trim(),
                    menuAria: menuBadge?.getAttribute('aria-label') || '',
                    acctVis: window.__fvpTest.vis('#m6-account-nav-badge'),
                    acctUnseen: Boolean(acctBadge && acctBadge.classList.contains('is-unseen'))
                  };
                })()
                """
            )
            assert with_hit["menuVis"] is True, with_hit
            assert with_hit["menuUnseen"] is True, with_hit
            assert int(with_hit["menuText"]) >= 1, with_hit
            assert "התאמ" in with_hit["menuAria"], with_hit
            assert with_hit["acctVis"] is True and with_hit["acctUnseen"] is True, with_hit

            # Toggle EN -> aria-label updates cleanly to English
            toggle_locale_via_ui(browser, after_ms=250)
            en_aria = str(
                browser.eval("document.getElementById('m6-menu-alerts-badge')?.getAttribute('aria-label') || ''")
                or ""
            )
            assert "new bonus seat match" in en_aria, f"Expected EN match label, got: {en_aria!r}"

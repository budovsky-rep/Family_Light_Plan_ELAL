"""Tier 1 Feature & Static Contract E2E Tests for Feature 1 ("What's New" & Deploy Guard).

Pure pytest module — ZERO unittest.TestCase subclasses so legacy run_e2e.py count stays 400.
"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

from tests.e2e.m7_upgrade.harness import M7TestEnv

REPO_ROOT = Path(__file__).resolve().parents[3]
WN_TEST_DIR = Path(__file__).resolve().parent


def test_wn_t1_serves_whats_new_json_and_blocks_reviewed_marker() -> None:
    with M7TestEnv() as env:
        client = env.make_guest_client()

        resp = client.get("/whats_new.json")
        assert resp.status_code == 200, f"GET /whats_new.json returned {resp.status_code}"
        ct = resp.headers.get("Content-Type", "")
        assert "application/json" in ct, f"Unexpected Content-Type: {ct!r}"
        assert resp.headers.get("Cache-Control") == "no-cache"
        payload = json.loads(resp.text)
        assert payload.get("schema_version") == 1
        assert len(payload.get("entries") or []) >= 4

        # Verify scripts/whats_new_reviewed.json is never exposed over HTTP
        for blocked_path in (
            "/scripts/whats_new_reviewed.json",
            "/../scripts/whats_new_reviewed.json",
            "/%2e%2e/scripts/whats_new_reviewed.json",
        ):
            r_blk = client.get(blocked_path)
            assert r_blk.status_code in (403, 404), (
                f"Expected 403/404 for {blocked_path}, got {r_blk.status_code}"
            )


def test_wn_t1_sw_js_has_v25_and_three_whats_new_static_assets() -> None:
    sw_text = (REPO_ROOT / "frontend/public/sw.js").read_text(encoding="utf-8")
    assert "const CACHE_NAME = 'family-vacation-planner-v31';" in sw_text
    for asset in ("'/whats_new.json'", "'/src/styles/whats_new.css'", "'/src/whats_new.js'"):
        assert asset in sw_text, f"Missing {asset} in frontend/public/sw.js STATIC_ASSETS"


def test_wn_t1_index_html_loads_assets_in_head_with_zero_static_feature1_dom() -> None:
    html = (REPO_ROOT / "frontend/index.html").read_text(encoding="utf-8")
    head_end = html.index("</head>")
    head_html = html[:head_end]
    body_html = html[head_end:]

    assert '<link rel="stylesheet" href="/src/styles/whats_new.css" />' in head_html
    assert '<script src="/src/whats_new.js" defer></script>' in head_html

    for forbidden_static_id in (
        "btn-whats-new",
        "whats-new-dot",
        "whats-new-dialog",
        "whats-new-banner",
        "btn-mobile-more-whats-new",
        "whats-new-mobile-dot",
        "whats-new-mobile-more-dot",
    ):
        assert forbidden_static_id not in html, (
            f"Static Feature 1 element {forbidden_static_id!r} must NOT exist in frontend/index.html"
        )
    assert "whats_new" not in body_html


def test_wn_t1_deploy_script_guard_present_before_gcloud_and_syntax_valid() -> None:
    deploy_path = REPO_ROOT / "deploy_argolis_gcp.sh"
    script_text = deploy_path.read_text(encoding="utf-8")
    guard_idx = script_text.index("scripts/whats_new_check.py --require-reviewed")
    skip_idx = script_text.index("SKIP_WHATS_NEW_CHECK")
    gcloud_idx = script_text.index('gcloud config set project "$PROJECT_ID"')
    assert skip_idx < gcloud_idx, "SKIP_WHATS_NEW_CHECK guard must precede gcloud config set project"
    assert guard_idx < gcloud_idx, "whats_new_check.py guard must precede gcloud config set project"

    proc = subprocess.run(
        ["bash", "-n", str(deploy_path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"bash -n deploy_argolis_gcp.sh failed: {proc.stderr}"


def test_wn_t1_pure_pytest_ast_guard_zero_unittest_testcases() -> None:
    for py_file in sorted(WN_TEST_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    base_name = ast.unparse(base)
                    assert "TestCase" not in base_name, (
                        f"{py_file.name} defines unittest.TestCase subclass {node.name}"
                    )
            if isinstance(node, ast.FunctionDef) and node.name == "load_tests":
                raise AssertionError(f"{py_file.name} must not define load_tests")

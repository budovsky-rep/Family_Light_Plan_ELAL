"""Standalone 4-tier opaque-box E2E test suite for the M7 upgrade & cleanup track.

Run via:
    python3 -m pytest -q tests/e2e/m7_upgrade/

All tests are pure pytest functions (`def test_*`) with zero `unittest.TestCase`
subclasses so they never collide with `tests/e2e/run_e2e.py`'s recursive
`unittest.TestLoader.discover()`.
"""

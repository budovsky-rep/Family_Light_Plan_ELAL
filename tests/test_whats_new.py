"""Unit & static invariant tests for Feature 1 ("What's New" & Deploy Guard)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WHATS_NEW_JSON = REPO_ROOT / "frontend/public/whats_new.json"
WHATS_NEW_JS = REPO_ROOT / "frontend/src/whats_new.js"
WHATS_NEW_CSS = REPO_ROOT / "frontend/src/styles/whats_new.css"
REVIEWED_JSON = REPO_ROOT / "scripts/whats_new_reviewed.json"
CHECK_SCRIPT = REPO_ROOT / "scripts/whats_new_check.py"
CONTENT_GUIDE_MD = REPO_ROOT / "docs/09_whats_new_content_guide.md"

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VERSION_RE = re.compile(r"\bv\d+(?:\.\d+)*\b", re.IGNORECASE)
COMMIT_SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)
HEBREW_CHAR_RE = re.compile(r"[\u0590-\u05ff]")
MD_PREFIX_RE = re.compile(r"^(?:#{1,6}\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+\.\s+|>\s+)*")

# Mirror exact F10 + Tier 4 forbidden client tokens so the 3 new assets are enforced equally.
REMOVED_UX_TOKENS = (
    "≤",
    "∞",
    "צייד בונוסים",
    "צייד",
    "ציד",
    "תעדוף חכם",
    "סינון קשיח",
    "מיקסום שנתי",
    "מצב חגי משק אוטומטי",
)
CASE_INSENSITIVE_FORBIDDEN_TOKENS = (
    "yoni",
    "budovsky",
    "בודובסקי",
    "חיסכון",
    "¢",
    "הערכת",
    "מזומן",
    "Est. Cash",
    "Est. Net Saved",
    "נקודות:",
    "לא מחייב",
    "non-binding",
    "נקודות מתמיד",
    "Matmid Points",
    "מחיר",
    "תעריפי ייחוס",
    "rbddataclients",
    "החופשה המומלצת ביותר",
    "בחירה מובילה",
    "חלופה מומלצת",
    "Best Overall Vacation",
    "Top Choice",
    "Alternative Option",
)
ADULTS_HE_RE = re.compile(r"(?<![א-ת])(?:של\s+)?(?:ה|ל|ב|ו|ש|כ)?בוגרים(?![א-ת])")
YONI_HE_RE = re.compile(r"(?<![א-ת])יוני(?![א-ת])")
JS_DOLLAR_RE = re.compile(r"\$(?!\{|/)")
PRICE_WORD_RE = re.compile(r"\bprice\b", re.IGNORECASE)


def _extract_supported_actions_from_js(js_text: str) -> set[str]:
    match = re.search(
        r"SUPPORTED_CTA_ACTIONS\s*=\s*Object\.freeze\(\{([^}]*)\}\)",
        js_text,
        re.DOTALL,
    )
    if not match:
        raise AssertionError("Could not locate SUPPORTED_CTA_ACTIONS in frontend/src/whats_new.js")
    body = match.group(1)
    return set(re.findall(r"\b([A-Z][A-Z0-9_]+)\s*:", body))


def _find_hebrew_rtl_violations(text: str) -> list[tuple[int, str]]:
    violations: list[tuple[int, str]] = []
    in_fence = False
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped or stripped == "---":
            continue
        if stripped.startswith("|"):
            # Verify every Hebrew table cell starts with U+200F
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            for cell in cells:
                if not cell or set(cell) <= {"-", ":", " "}:
                    continue
                if HEBREW_CHAR_RE.search(cell) and not cell.startswith("\u200f"):
                    violations.append((lineno, f"table cell missing U+200F: {cell!r}"))
            continue
        body = MD_PREFIX_RE.sub("", stripped)
        if HEBREW_CHAR_RE.search(body) and not body.startswith("\u200f"):
            violations.append((lineno, raw_line))
    return violations


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr}")
    return proc


def _init_temp_git_repo(repo: Path) -> str:
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    (repo / "frontend/public").mkdir(parents=True, exist_ok=True)
    (repo / "frontend/public/whats_new.json").write_text(
        json.dumps({"schema_version": 1, "entries": []}), encoding="utf-8"
    )
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "scripts/whats_new_reviewed.json").write_text(
        json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
    )
    _git(repo, "add", "scripts/whats_new_reviewed.json")
    _git(repo, "commit", "-m", "add reviewed marker")
    # Advance reviewed marker to this commit so baseline is clean
    head2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "scripts/whats_new_reviewed.json").write_text(
        json.dumps({"reviewed_through_commit": head2}), encoding="utf-8"
    )
    _git(repo, "add", "scripts/whats_new_reviewed.json")
    _git(repo, "commit", "-m", "pin baseline reviewed commit")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


class TestWhatsNewContentAndAssets(unittest.TestCase):
    def test_whats_new_json_schema_entries_and_copy_rules(self) -> None:
        raw_text = WHATS_NEW_JSON.read_text(encoding="utf-8")
        data = json.loads(raw_text)
        self.assertEqual(data.get("schema_version"), 1)
        entries = data.get("entries")
        self.assertIsInstance(entries, list)
        self.assertGreaterEqual(len(entries), 4)

        supported_actions = _extract_supported_actions_from_js(WHATS_NEW_JS.read_text(encoding="utf-8"))
        self.assertEqual(
            supported_actions,
            {"OPEN_ONE_WAY_SEARCH", "OPEN_CABIN_FILTER", "OPEN_ALERTS", "OPEN_FEEDBACK"},
        )

        seen_ids: set[str] = set()
        entries_by_id: dict[str, dict] = {}
        for entry in entries:
            self.assertIsInstance(entry, dict)
            eid = entry.get("id")
            self.assertIsInstance(eid, str)
            self.assertTrue(eid.strip())
            self.assertNotIn(eid, seen_ids, f"Duplicate entry id: {eid}")
            seen_ids.add(eid)
            entries_by_id[eid] = entry

            pub = entry.get("published_on")
            self.assertIsInstance(pub, str)
            self.assertRegex(pub, DATE_RE)

            self.assertIn(entry.get("kind"), ("NEW", "IMPROVED"))
            self.assertIsInstance(entry.get("major"), bool)

            text_fields = [
                entry.get("title_he"),
                entry.get("title_en"),
                entry.get("body_he"),
                entry.get("body_en"),
            ]
            for val in text_fields:
                self.assertIsInstance(val, str)
                self.assertTrue(val.strip())

            cta = entry.get("cta")
            if cta is not None:
                self.assertIsInstance(cta, dict)
                self.assertIn(cta.get("action"), supported_actions)
                self.assertIsInstance(cta.get("label_he"), str)
                self.assertTrue(cta["label_he"].strip())
                self.assertIsInstance(cta.get("label_en"), str)
                self.assertTrue(cta["label_en"].strip())
                text_fields.extend([cta["label_he"], cta["label_en"]])

            for val in text_fields:
                self.assertIsNone(
                    VERSION_RE.search(val),
                    f"Version string found in whats_new.json entry {eid!r}: {val!r}",
                )
                self.assertIsNone(
                    COMMIT_SHA_RE.search(val),
                    f"Commit SHA-like token found in whats_new.json entry {eid!r}: {val!r}",
                )

        # Verify no version or commit SHA appears anywhere in raw whats_new.json
        self.assertIsNone(VERSION_RE.search(raw_text))
        self.assertIsNone(COMMIT_SHA_RE.search(raw_text))

        # Verify expected entries (Soonest sort & weekdays + Rebrand + Header language switcher + Official award pricing + 70 destinations + Tuesday multi-cabin + 3 master-plan features + 5 prior entries)
        self.assertEqual(
            [e["id"] for e in entries[:15]],
            [
                "optional-deals-and-hot-drops-emails",
                "soonest-sort-weekend-months-and-card-weekdays",
                "bonusflights-rebrand-golden-hour-redesign",
                "header-language-switcher",
                "elal-official-award-pricing-flycard",
                "all-70-elal-destinations",
                "tuesday-deal-multi-cabin",
                "demand-heatmap",
                "smart-search-weekends",
                "flexible-range-search",
                "feedback-report",
                "one-way-search",
                "cabin-filter",
                "one-click-alert",
                "award-available-guide",
            ],
        )
        self.assertEqual(entries_by_id["bonusflights-rebrand-golden-hour-redesign"]["kind"], "NEW")
        self.assertTrue(entries_by_id["bonusflights-rebrand-golden-hour-redesign"]["major"])
        self.assertNotIn("cta", entries_by_id["bonusflights-rebrand-golden-hour-redesign"])
        self.assertEqual(entries_by_id["header-language-switcher"]["kind"], "NEW")
        self.assertFalse(entries_by_id["header-language-switcher"]["major"])
        self.assertNotIn("cta", entries_by_id["header-language-switcher"])
        self.assertEqual(entries_by_id["elal-official-award-pricing-flycard"]["kind"], "NEW")
        self.assertTrue(entries_by_id["elal-official-award-pricing-flycard"]["major"])
        self.assertNotIn("cta", entries_by_id["elal-official-award-pricing-flycard"])
        self.assertEqual(entries_by_id["all-70-elal-destinations"]["kind"], "NEW")
        self.assertTrue(entries_by_id["all-70-elal-destinations"]["major"])
        self.assertNotIn("cta", entries_by_id["all-70-elal-destinations"])
        self.assertEqual(entries_by_id["tuesday-deal-multi-cabin"]["kind"], "IMPROVED")
        self.assertTrue(entries_by_id["tuesday-deal-multi-cabin"]["major"])
        self.assertNotIn("cta", entries_by_id["tuesday-deal-multi-cabin"])
        for new_id in ("demand-heatmap", "smart-search-weekends", "flexible-range-search"):
            self.assertEqual(entries_by_id[new_id]["kind"], "NEW")
            self.assertTrue(entries_by_id[new_id]["major"])
            self.assertNotIn("cta", entries_by_id[new_id])
        self.assertFalse(entries_by_id["feedback-report"]["major"])
        self.assertTrue(entries_by_id["one-way-search"]["major"])
        self.assertTrue(entries_by_id["cabin-filter"]["major"])
        self.assertFalse(entries_by_id["one-click-alert"]["major"])
        self.assertFalse(entries_by_id["award-available-guide"]["major"])
        self.assertNotIn("cta", entries_by_id["award-available-guide"])

    def test_whats_new_reviewed_json_format(self) -> None:
        self.assertTrue(REVIEWED_JSON.is_file(), "scripts/whats_new_reviewed.json must exist")
        marker = json.loads(REVIEWED_JSON.read_text(encoding="utf-8"))
        self.assertIsInstance(marker, dict)
        sha = marker.get("reviewed_through_commit")
        self.assertIsInstance(sha, str)
        self.assertRegex(sha, r"^[0-9a-f]{7,40}$")

    def test_new_client_assets_obey_repo_forbidden_tokens_and_css_invariants(self) -> None:
        assets = (WHATS_NEW_JSON, WHATS_NEW_JS, WHATS_NEW_CSS)
        for path in assets:
            txt = path.read_text(encoding="utf-8")
            lower = txt.lower()
            for tok in REMOVED_UX_TOKENS:
                self.assertNotIn(tok, txt, f"Removed UX token {tok!r} in {path.name}")
            self.assertIsNone(ADULTS_HE_RE.search(txt), f"Forbidden Hebrew word in {path.name}")
            self.assertIsNone(YONI_HE_RE.search(txt), f"Forbidden name in {path.name}")
            if path.suffix == ".js":
                self.assertIsNone(JS_DOLLAR_RE.search(txt), f"Bare '$' found in {path.name}")
            else:
                self.assertNotIn("$", txt, f"'$' found in {path.name}")
            for tok in CASE_INSENSITIVE_FORBIDDEN_TOKENS:
                self.assertNotIn(tok.lower(), lower, f"Forbidden token {tok!r} in {path.name}")
            self.assertIsNone(PRICE_WORD_RE.search(txt), f"'price' found in {path.name}")
            self.assertNotIn("(ANYWHERE)", txt, f"'(ANYWHERE)' found in {path.name}")
            self.assertNotIn("proposal-header-actions", txt)

        css = WHATS_NEW_CSS.read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"(?i)(left|right|ellipsis)", css),
            [],
            "whats_new.css must not contain left, right, or ellipsis (even in comments)",
        )
        self.assertEqual(
            re.findall(r"@media[^{]*max-width", css, re.IGNORECASE),
            [],
            "whats_new.css must be mobile-first with zero max-width media queries",
        )
        self.assertNotIn("@font-face", css)
        self.assertNotIn(":root", css)

    def test_content_guide_hebrew_rtl_formatting(self) -> None:
        self.assertTrue(CONTENT_GUIDE_MD.is_file())
        content = CONTENT_GUIDE_MD.read_text(encoding="utf-8")
        violations = _find_hebrew_rtl_violations(content)
        self.assertEqual(
            violations,
            [],
            f"Hebrew RTL violations in docs/09_whats_new_content_guide.md: {violations}",
        )


class TestWhatsNewCheckScript(unittest.TestCase):
    def _run_check(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CHECK_SCRIPT), "--repo-root", str(repo), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_clean_when_reviewed_equals_head(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            head = _init_temp_git_repo(repo)
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
            )
            proc = self._run_check(repo, "--require-reviewed")
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_flags_unreviewed_frontend_and_lists_with_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            head = _init_temp_git_repo(repo)
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
            )
            (repo / "frontend/src").mkdir(parents=True, exist_ok=True)
            (repo / "frontend/src/app.js").write_text("// change\n", encoding="utf-8")
            _git(repo, "add", "frontend/src/app.js")
            _git(repo, "commit", "-m", "add new search button")

            proc_req = self._run_check(repo, "--require-reviewed")
            self.assertEqual(proc_req.returncode, 1)
            self.assertIn("add new search button", proc_req.stderr)

            proc_list = self._run_check(repo, "--list")
            self.assertEqual(proc_list.returncode, 0)
            self.assertIn("add new search button", proc_list.stdout)

    def test_flags_backend_extension_and_userscript_commits(self) -> None:
        for rel_path in (
            "backend/app/main.py",
            "chrome_extension/manifest.json",
            "ios_safari_userscript/script.js",
        ):
            with self.subTest(rel_path=rel_path):
                with tempfile.TemporaryDirectory() as tmp:
                    repo = Path(tmp) / "repo"
                    repo.mkdir()
                    head = _init_temp_git_repo(repo)
                    (repo / "scripts/whats_new_reviewed.json").write_text(
                        json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
                    )
                    target = repo / rel_path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("update\n", encoding="utf-8")
                    _git(repo, "add", rel_path)
                    _git(repo, "commit", "-m", f"touch {rel_path}")

                    proc = self._run_check(repo, "--require-reviewed")
                    self.assertEqual(proc.returncode, 1)
                    self.assertIn(f"touch {rel_path}", proc.stderr)

    def test_passes_when_commit_also_updates_whats_new_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            head = _init_temp_git_repo(repo)
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
            )
            (repo / "frontend/src").mkdir(parents=True, exist_ok=True)
            (repo / "frontend/src/app.js").write_text("// feature\n", encoding="utf-8")
            (repo / "frontend/public/whats_new.json").write_text(
                json.dumps({"schema_version": 1, "entries": [{"id": "new-feat"}]}),
                encoding="utf-8",
            )
            _git(repo, "add", "frontend/src/app.js", "frontend/public/whats_new.json")
            _git(repo, "commit", "-m", "ship feature with whats_new entry")

            proc = self._run_check(repo, "--require-reviewed")
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_passes_for_docs_and_tests_only_commits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            head = _init_temp_git_repo(repo)
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
            )
            (repo / "docs").mkdir(exist_ok=True)
            (repo / "tests").mkdir(exist_ok=True)
            (repo / "docs/note.md").write_text("doc\n", encoding="utf-8")
            (repo / "tests/test_x.py").write_text("# test\n", encoding="utf-8")
            _git(repo, "add", "docs/note.md", "tests/test_x.py")
            _git(repo, "commit", "-m", "docs and tests only")

            proc = self._run_check(repo, "--require-reviewed")
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_fails_on_missing_or_orphaned_post_rebase_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _init_temp_git_repo(repo)

            # 1. Completely nonexistent SHA
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": "deadbeef1234567890"}),
                encoding="utf-8",
            )
            proc_missing = self._run_check(repo, "--require-reviewed")
            self.assertEqual(proc_missing.returncode, 1)
            self.assertIn("not an ancestor of HEAD", proc_missing.stderr)

            # 2. Post-amend orphaned SHA that still exists in .git/objects!
            (repo / "README.md").write_text("before amend\n", encoding="utf-8")
            _git(repo, "add", "README.md")
            _git(repo, "commit", "-m", "commit before amend")
            orphaned_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            (repo / "README.md").write_text("after amend\n", encoding="utf-8")
            _git(repo, "add", "README.md")
            _git(repo, "commit", "--amend", "-m", "amended commit")

            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": orphaned_sha}),
                encoding="utf-8",
            )
            proc_orphan = self._run_check(repo, "--require-reviewed")
            self.assertEqual(proc_orphan.returncode, 1)
            self.assertIn("not an ancestor of HEAD", proc_orphan.stderr)

    def test_exits_zero_when_no_git_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plain_dir = Path(tmp) / "deploy_bundle"
            plain_dir.mkdir()
            proc = self._run_check(plain_dir, "--require-reviewed")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("no .git metadata", proc.stdout)

    def test_supports_git_worktree_dot_git_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            wt = base / "wt"
            repo.mkdir()
            head = _init_temp_git_repo(repo)
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": head}), encoding="utf-8"
            )
            _git(repo, "add", "scripts/whats_new_reviewed.json")
            _git(repo, "commit", "--allow-empty", "-m", "sync marker")
            head2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
            (repo / "scripts/whats_new_reviewed.json").write_text(
                json.dumps({"reviewed_through_commit": head2}), encoding="utf-8"
            )
            _git(repo, "add", "scripts/whats_new_reviewed.json")
            _git(repo, "commit", "-m", "pin head2")
            _git(repo, "worktree", "add", "-b", "wt-branch", str(wt), "HEAD")
            self.assertTrue((wt / ".git").is_file(), "Worktree .git must be a file")

            proc_clean = self._run_check(wt, "--require-reviewed")
            self.assertEqual(proc_clean.returncode, 0, proc_clean.stderr)

            (wt / "frontend/src").mkdir(parents=True, exist_ok=True)
            (wt / "frontend/src/extra.js").write_text("// wt change\n", encoding="utf-8")
            _git(wt, "add", "frontend/src/extra.js")
            _git(wt, "commit", "-m", "worktree unreviewed change")
            proc_dirty = self._run_check(wt, "--require-reviewed")
            self.assertEqual(proc_dirty.returncode, 1)
            self.assertIn("worktree unreviewed change", proc_dirty.stderr)


if __name__ == "__main__":
    unittest.main()

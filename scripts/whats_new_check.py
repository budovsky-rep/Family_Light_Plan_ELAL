#!/usr/bin/env python3
"""Check for user-facing commits not yet reviewed for What's New.

Usage:
  python3 scripts/whats_new_check.py --require-reviewed
  python3 scripts/whats_new_check.py --list
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

WATCHED_PREFIXES = (
    "frontend/",
    "backend/",
    "chrome_extension/",
    "ios_safari_userscript/",
)
WHATS_NEW_REL = "frontend/public/whats_new.json"
REVIEWED_REL = "scripts/whats_new_reviewed.json"
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def _run_git(repo_root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def _parse_commits(raw_output: str) -> list[tuple[str, str, list[str]]]:
    commits: list[tuple[str, str, list[str]]] = []
    for chunk in raw_output.split("\x1e"):
        lines = [line.strip() for line in chunk.splitlines() if line.strip()]
        if not lines:
            continue
        header = lines[0]
        if "\t" in header:
            sha, subject = header.split("\t", 1)
        else:
            sha, subject = header, ""
        files = lines[1:]
        commits.append((sha.strip(), subject.strip(), files))
    return commits


def _is_unreviewed_commit(files: Iterable[str]) -> bool:
    file_list = list(files)
    touches_watched = any(f.startswith(WATCHED_PREFIXES) for f in file_list)
    if not touches_watched:
        return False
    return WHATS_NEW_REL not in file_list


def check_repo(repo_root: Path, *, require_reviewed: bool) -> int:
    if not (repo_root / ".git").exists():
        print(
            "What's New check skipped: no .git metadata found in this directory.",
            file=sys.stdout,
        )
        return 0

    reviewed_path = repo_root / REVIEWED_REL
    if not reviewed_path.is_file():
        print(
            f"ERROR: Missing review marker file '{REVIEWED_REL}'.\n"
            f"Create it with {{\"reviewed_through_commit\": \"<commit-sha>\"}}.",
            file=sys.stderr,
        )
        return 1

    try:
        marker = json.loads(reviewed_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(
            f"ERROR: Could not read '{REVIEWED_REL}': {exc}",
            file=sys.stderr,
        )
        return 1

    sha = marker.get("reviewed_through_commit") if isinstance(marker, dict) else None
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        print(
            f"ERROR: Invalid 'reviewed_through_commit' in '{REVIEWED_REL}': {sha!r}.\n"
            "Set it to a valid lowercase hex commit SHA (7-40 chars).",
            file=sys.stderr,
        )
        return 1

    verify_proc = _run_git(repo_root, ["rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"])
    ancestor_proc = _run_git(repo_root, ["merge-base", "--is-ancestor", sha, "HEAD"])
    if verify_proc.returncode != 0 or ancestor_proc.returncode != 0:
        print(
            f"ERROR: reviewed_through_commit '{sha}' in '{REVIEWED_REL}' is not an ancestor of HEAD.\n"
            "This usually happens after a rebase, squash, or history rewrite.\n"
            "Reset 'reviewed_through_commit' to a valid commit on the current branch before deploying.",
            file=sys.stderr,
        )
        return 1

    log_proc = _run_git(
        repo_root,
        [
            "-c",
            "core.quotepath=false",
            "log",
            "--no-merges",
            "--no-renames",
            "--format=%x1e%H%x09%s",
            "--name-only",
            f"{sha}..HEAD",
        ],
    )
    if log_proc.returncode != 0:
        print(
            f"ERROR: git log failed: {log_proc.stderr.strip()}",
            file=sys.stderr,
        )
        return 1

    unreviewed = [
        (c_sha, subject)
        for c_sha, subject, files in _parse_commits(log_proc.stdout)
        if _is_unreviewed_commit(files)
    ]

    if not unreviewed:
        print("What's New check passed: no unreviewed user-facing commits.")
        return 0

    stream = sys.stderr if require_reviewed else sys.stdout
    print(
        f"Found {len(unreviewed)} unreviewed commit(s) touching watched paths since {sha[:10]}:",
        file=stream,
    )
    for c_sha, subject in unreviewed:
        print(f"  - {c_sha[:10]} {subject}", file=stream)

    if require_reviewed:
        print(
            "\nAction required before deploying:\n"
            f"  1) If user-facing: add or update an entry in '{WHATS_NEW_REL}', OR\n"
            f"  2) If internal-only: advance 'reviewed_through_commit' in '{REVIEWED_REL}' to HEAD.\n"
            "Emergency bypass: SKIP_WHATS_NEW_CHECK=1",
            file=sys.stderr,
        )
        return 1

    return 0


def main(argv: list[str] | None = None) -> int:
    default_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Verify user-facing commits are reviewed for What's New."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--require-reviewed",
        action="store_true",
        help="Exit 1 if any unreviewed user-facing commits exist since reviewed_through_commit.",
    )
    mode_group.add_argument(
        "--list",
        action="store_true",
        help="Print unreviewed user-facing commits and exit 0.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_root,
        help="Path to repository root (defaults to parent of scripts/).",
    )
    args = parser.parse_args(argv)
    require_reviewed = bool(args.require_reviewed or not args.list)
    return check_repo(args.repo_root.resolve(), require_reviewed=require_reviewed)


if __name__ == "__main__":
    raise SystemExit(main())

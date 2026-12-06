"""Per-file coverage gate (docs/design/04-testing.md section 14, brief section 4).

Every backend file that the branch adds or changes needs at least 85 % line + branch coverage
in ``coverage.json`` (``pytest --cov --cov-report=json``); files under 10 statements are exempt.
Changed files are ``git diff --name-only --diff-filter=AM $(git merge-base <base> HEAD)``.

Usage: ``uv run python scripts/check_coverage.py [--report coverage.json] [--base origin/staging]``
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

THRESHOLD = 85.0
MIN_STATEMENTS = 10
PACKAGE = "backend/parlarr"
# Alembic imports revision files under its own module names, which coverage's package-based
# source filter does not attribute to parlarr; tests/db/test_migrations.py runs every revision
# up and down instead.
UNMEASURED = ("backend/parlarr/db/migrations/",)


def _git(*args: str) -> str:
    command = ["git", *args]
    return subprocess.run(  # noqa: S603 - fixed git command, no shell
        command, check=True, capture_output=True, text=True
    ).stdout


def changed_files(base_ref: str) -> list[str]:
    base = _git("merge-base", base_ref, "HEAD").strip()
    names = _git("diff", "--name-only", "--diff-filter=AM", base, "--", PACKAGE).split()
    return sorted(n for n in names if n.endswith(".py") and not n.startswith(UNMEASURED))


def failures(report: dict[str, Any], files: list[str]) -> list[str]:
    """One line per file below the threshold (or missing from the report)."""
    found = []
    for name in files:
        entry = report["files"].get(name)
        if entry is None:
            found.append(f"{name}: not measured (never imported by a test?)")
            continue
        summary = entry["summary"]
        if summary["num_statements"] >= MIN_STATEMENTS and summary["percent_covered"] < THRESHOLD:
            found.append(f"{name}: {summary['percent_covered']:.1f} % < {THRESHOLD:.0f} %")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, default=Path("coverage.json"))
    parser.add_argument("--base", default="origin/staging")
    args = parser.parse_args(argv)
    report = json.loads(args.report.read_text(encoding="utf-8"))
    files = changed_files(args.base)
    problems = failures(report, files)
    for line in problems:
        print(line, file=sys.stderr)
    print(f"{len(files)} changed backend file(s) checked, {len(problems)} below the threshold")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

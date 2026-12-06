"""Test helpers shared by every test package (docs/design/04-testing.md section 5.1)."""

from __future__ import annotations

import difflib
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).parent
GOLDEN_DIR = TESTS_DIR / "fixtures" / "golden"
REQUIRED = {
    name.strip() for name in os.environ.get("PARLARR_REQUIRE", "").split(",") if name.strip()
}


def require(name: str, available: bool, reason: str) -> None:
    """Skip when a tool is missing, or fail when PARLARR_REQUIRE lists it.

    CI must not skip silently.
    """
    if not available:
        if name in REQUIRED:
            pytest.fail(f"{reason} (required by PARLARR_REQUIRE)")
        pytest.skip(reason)


@cache
def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@cache
def has_libass() -> bool:
    if not has_ffmpeg():
        return False
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, check=False
    ).stdout
    return any(line.split()[1:2] == ["subtitles"] for line in out.splitlines() if line.strip())


class Golden:
    def __init__(self, request: pytest.FixtureRequest) -> None:
        self.update = bool(request.config.getoption("--update-golden"))

    def check(self, actual: str | bytes, name: str) -> None:
        """Compare with tests/fixtures/golden/<name>, e.g. name="inline/fr_acd.ass"."""
        data = actual.encode() if isinstance(actual, str) else actual
        path = GOLDEN_DIR / name
        if self.update:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return
        if not path.exists():
            pytest.fail(f"golden file {path.relative_to(TESTS_DIR)} is missing; run: make golden")
        expected = path.read_bytes()
        if data != expected:
            diff = difflib.unified_diff(
                expected.decode(errors="replace").splitlines(),
                data.decode(errors="replace").splitlines(),
                "golden",
                "actual",
                lineterm="",
            )
            pytest.fail(f"{path.relative_to(TESTS_DIR)} differs:\n" + "\n".join(list(diff)[:80]))


def wait_for(
    predicate: Callable[[], object], *, timeout: float = 10, interval: float = 0.05
) -> object:
    """Poll until predicate() is truthy.

    This is the only allowed way to wait for another thread or process.
    """
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            pytest.fail(f"condition not met within {timeout} s")
        time.sleep(interval)

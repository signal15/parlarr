"""The per-test timeout of tests/plugins/timeout.py (issue #82)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# The shape of the hang in issue #82: a task the test left behind does not finish when the loop
# closes, so anyio's runner waits in asyncio's _cancel_all_tasks forever.
HANGING_TEST = """
import asyncio

import pytest

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def stubborn():
    while True:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass


async def test_leaves_a_task_behind():
    asyncio.get_running_loop().create_task(stubborn(), name="stubborn")


def test_after_the_hang():
    pass
"""


@pytest.mark.integration
def test_a_hang_ends_the_run_with_the_test_id_and_the_stuck_task(tmp_path: Path) -> None:
    (tmp_path / "test_hang.py").write_text(HANGING_TEST)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.plugins.timeout", "-p", "no:cacheprovider"]
        + ["-o", "test_timeout=1", "test_hang.py"],
        cwd=tmp_path,
        env=os.environ | {"PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert "+++ Timeout: test_hang.py::test_leaves_a_task_behind took longer than 1 s +++" in (
        result.stderr
    )
    assert "_cancel_all_tasks" in result.stderr  # the stack of every thread
    assert "name='stubborn'" in result.stderr and "in stubborn" in result.stderr  # the task
    assert "test_after_the_hang" not in result.stdout + result.stderr

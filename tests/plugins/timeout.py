"""Per-test timeout (issue #82; docs/design/04-testing.md section 4).

A test whose setup, call and teardown together take longer than ``test_timeout`` seconds (ini
option, default 120, 0 disables it) prints its node id, the stack of every thread and every
task of the event loop the main thread is running, then ends the run with exit status 1. A hang
therefore fails within minutes with a traceback that names the test (and, for an asyncio hang,
the task that does not finish), instead of using up the CI job's ``timeout-minutes``. This is
pytest-timeout's ``thread`` method with the standard library.
"""

from __future__ import annotations

import asyncio
import faulthandler
import os
import sys
import threading
from collections.abc import Iterator
from typing import Any, TextIO

import pytest

DEFAULT_TIMEOUT_S = 120
_stderr: list[int] = []  # a copy of the real stderr: fd 2 is redirected while a test captures
_timers: list[threading.Timer] = []  # the running test's timer


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini(
        "test_timeout",
        f"seconds one test (setup, call and teardown) may take; 0 = no limit "
        f"(default {DEFAULT_TIMEOUT_S})",
        default=str(DEFAULT_TIMEOUT_S),
    )


def pytest_configure(config: pytest.Config) -> None:
    _stderr.append(os.dup(sys.stderr.fileno()))


def pytest_unconfigure(config: pytest.Config) -> None:
    while _stderr:
        os.close(_stderr.pop())


def _main_thread_loop() -> asyncio.AbstractEventLoop | None:
    """The event loop whose method is on the main thread's stack (anyio's test runner)."""
    frame = sys._current_frames().get(threading.main_thread().ident or 0)
    while frame is not None:
        if isinstance(owner := frame.f_locals.get("self"), asyncio.AbstractEventLoop):
            return owner
        frame = frame.f_back
    return None


def _expire(nodeid: str, seconds: float) -> None:
    fd = _stderr[0]
    os.write(fd, f"\n+++ Timeout: {nodeid} took longer than {seconds:g} s +++\n".encode())
    faulthandler.dump_traceback(fd, all_threads=True)
    if (loop := _main_thread_loop()) is not None:
        with os.fdopen(os.dup(fd), "w") as out:
            out.write("\n+++ Tasks of the main thread's event loop +++\n")
            for task in asyncio.all_tasks(loop):
                _print_task(task, out)
    os._exit(1)


def _print_task(task: asyncio.Task[object], out: TextIO) -> None:
    """The task and the chain of coroutines it is suspended in, outermost first (unlike
    Task.print_stack, which shows only the outermost)."""
    out.write(f"{task!r}\n")
    coro: Any = task.get_coro()
    while coro is not None:
        if (
            frame := getattr(coro, "cr_frame", None) or getattr(coro, "gi_frame", None)
        ) is not None:
            code = frame.f_code
            out.write(f'  File "{code.co_filename}", line {frame.f_lineno}, in {code.co_name}\n')
        coro = getattr(coro, "cr_await", None) or getattr(coro, "gi_yieldfrom", None)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Iterator[None]:
    seconds = float(item.config.getini("test_timeout"))
    if seconds <= 0:
        return (yield)
    timer = threading.Timer(seconds, _expire, (item.nodeid, seconds))
    timer.daemon = True
    timer.start()
    _timers.append(timer)
    try:
        return (yield)
    finally:
        timer.cancel()
        _timers.remove(timer)


@pytest.hookimpl(tryfirst=True)
def pytest_enter_pdb() -> None:
    """No timeout while someone debugs the test."""
    for timer in _timers:
        timer.cancel()

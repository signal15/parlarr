"""``POST /api/v1/system/restart`` (01-architecture.md section 2.2, D-A11, PR-15 acceptance 6,
04-testing.md R9)."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from parlarr.api.routes import restart
from tests.plugins.app import PASSWORD, complete_setup, make_client, running_app
from tests.plugins.jobs import wait_until

pytestmark = pytest.mark.anyio


class FakeServer:
    should_exit = False


async def test_restart_needs_the_api_key(db_url: str) -> None:
    async with running_app() as app:
        await complete_setup(app)
        async with make_client(app) as anon:
            response = await anon.post("/api/v1/system/restart")
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_restart_returns_202_shuts_down_and_re_executes(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 6 with a patched os.execv: the process is replaced after the shutdown."""
    server = FakeServer()
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(restart, "running_server", lambda: server)
    monkeypatch.setattr(os, "execv", lambda path, args: calls.append((path, list(args))))
    async with running_app() as app:
        done = await complete_setup(app)
        async with make_client(app, api_key=done.api_key) as client:
            response = await client.post("/api/v1/system/restart")
        assert (response.status_code, response.content) == (202, b"")

        async def asked_to_exit() -> bool:
            return server.should_exit

        await wait_until(asked_to_exit)
        assert calls == []  # not before the shutdown sequence
    assert calls == [(sys.executable, [sys.executable, "-m", "parlarr", *sys.argv[1:]])]


async def test_restart_outside_parlarr_serve_is_unavailable(db_url: str) -> None:
    async with running_app() as app:
        done = await complete_setup(app)
        async with make_client(app, api_key=done.api_key) as client:
            response = await client.post("/api/v1/system/restart")
        assert (response.status_code, response.json()["code"]) == (503, "unavailable")
        assert not getattr(app.state, "restart_requested", False)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def call(url: str, method: str = "GET", key: str | None = None, body: Any = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 (loopback)
    request.add_header("Content-Type", "application/json")
    if key:
        request.add_header("X-Api-Key", key)
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
        raw = response.read()
        return json.loads(raw) if raw else response.status


def wait_for(predicate: Any, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise TimeoutError("condition not met")
        time.sleep(0.1)


def pinged(base: str) -> bool:
    try:
        return bool(call(f"{base}/ping") == {"status": "OK"})
    except urllib.error.URLError, OSError:
        return False


@pytest.mark.integration
@pytest.mark.slow
def test_r9_restart_re_executes_the_same_process(tmp_path: Path) -> None:
    """R9: a real ``parlarr serve``; the restart keeps the PID and starts a new app."""
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "PARLARR_CONFIG_DIR": str(tmp_path / "config"),
        "PARLARR_DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path}/config/parlarr.db",
    }
    env.pop("PARLARR_URL_BASE", None)
    command = [sys.executable, "-m", "parlarr", "serve", "--host", "127.0.0.1", "--port", str(port)]
    process = subprocess.Popen(
        command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        wait_for(lambda: pinged(base))
        credentials = {"username": "admin", "password": PASSWORD}
        call(f"{base}/api/v1/setup/credentials", "POST", body=credentials)
        key = (
            subprocess.run(
                [sys.executable, "-m", "parlarr", "apikey"],
                env=env,
                capture_output=True,
                check=True,
            )
            .stdout.decode()
            .strip()
        )
        first = call(f"{base}/api/v1/system/status", key=key)["startTime"]
        assert call(f"{base}/api/v1/system/restart", "POST", key=key) == 202

        def restarted() -> bool:
            try:
                return bool(call(f"{base}/api/v1/system/status", key=key)["startTime"] != first)
            except urllib.error.URLError, OSError:
                return False

        wait_for(restarted)
        assert process.poll() is None  # the same process (PID) runs the new app
    finally:
        process.terminate()
        process.wait(timeout=15)

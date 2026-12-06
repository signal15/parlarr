"""The layers users reach: the ``parlarr`` CLI entry points and the HTTP server."""

import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx2
import pytest

import parlarr
from parlarr import __main__ as entry
from parlarr import cli
from parlarr.api.app import create_app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_run(server: cli.Server) -> None:
        config = server.config
        captured.update(
            app=config.app,
            factory=config.factory,
            host=config.host,
            port=config.port,
            proxy_headers=config.proxy_headers,
            timeout_graceful_shutdown=config.timeout_graceful_shutdown,
        )

    monkeypatch.setattr(cli.Server, "run", fake_run)
    monkeypatch.setenv("PARLARR_PORT", "1")  # recorded, so the value serve sets is undone
    monkeypatch.delenv("PARLARR_PORT")
    return captured


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    assert capsys.readouterr().out.strip() == f"Parlarr {parlarr.__version__}"
    assert parlarr.APP_NAME == "Parlarr"


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as info:
        cli.main([])
    assert info.value.code == 2
    assert "COMMAND" in capsys.readouterr().err


def test_serve_defaults(served: dict[str, Any]) -> None:
    assert cli.main(["serve"]) == 0
    assert served == {
        "app": "parlarr.api.app:create_app",
        "factory": True,
        "host": "0.0.0.0",
        "port": 9797,
        "proxy_headers": False,
        "timeout_graceful_shutdown": 1,
    }
    assert entry.main is cli.main


def test_serve_port_from_env_and_flag(
    served: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARLARR_PORT", "8123")
    cli.main(["serve", "--host", "127.0.0.1"])
    assert (served["host"], served["port"]) == ("127.0.0.1", 8123)
    cli.main(["serve", "--port", "8124"])
    assert served["port"] == 8124


@pytest.mark.parametrize("argv", [["serve", "--port", "0"], ["serve", "--port", "http"]])
def test_serve_rejects_bad_ports(served: dict[str, Any], argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(argv)
    assert served == {}


def test_serve_rejects_bad_env_port(
    served: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PARLARR_PORT", "70000")
    with pytest.raises(SystemExit):
        cli.main(["serve"])
    assert "PARLARR_PORT" in capsys.readouterr().err
    assert served == {}


@pytest.mark.anyio
async def test_ping_needs_no_authentication() -> None:
    """GET /ping is the unauthenticated healthcheck (brief D10): no API key, still 200."""
    transport = httpx2.ASGITransport(app=create_app())
    async with httpx2.AsyncClient(transport=transport, base_url="http://parlarr") as client:
        response = await client.get("/ping")
        assert response.status_code == 200
        assert response.json() == {"status": "OK"}


@pytest.mark.integration
def test_parlarr_serve_answers_ping(tmp_path: Path) -> None:
    port = free_port()
    command = [sys.executable, "-m", "parlarr", "serve", "--host", "127.0.0.1", "--port", str(port)]
    env = {"PATH": "/usr/bin:/bin", "PARLARR_CONFIG_DIR": str(tmp_path / "config")}
    server = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True
    )
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                response = httpx2.get(f"http://127.0.0.1:{port}/ping", timeout=1)
                break
            except httpx2.TransportError:
                if time.monotonic() > deadline or server.poll() is not None:
                    raise
                time.sleep(0.1)
        assert response.json() == {"status": "OK"}
        status = httpx2.get(f"http://127.0.0.1:{port}/api/v1/system/status", timeout=5)
        assert status.json()["code"] == "setup_required"
        server.send_signal(signal.SIGTERM)
        out, _ = server.communicate(timeout=10)  # well inside Docker's 10 s budget
        # Uvicorn re-raises the captured signal after a graceful shutdown.
        assert server.returncode in (0, -signal.SIGTERM)
        assert "Application shutdown complete" in out
    finally:
        if server.poll() is None:
            server.kill()
            server.communicate(timeout=10)

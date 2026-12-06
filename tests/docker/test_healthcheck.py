"""docker/healthcheck.py (the image's HEALTHCHECK) against a local stand-in for the app."""

import http.server
import os
import socketserver
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker" / "healthcheck.py"


class PingHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        ok = self.path == self.server.ping_path  # type: ignore[attr-defined]
        self.send_response(200 if ok else 404)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[socketserver.TCPServer]:
    # TCPServer, not HTTPServer: HTTPServer.server_bind does a slow reverse DNS lookup.
    httpd = socketserver.TCPServer(("127.0.0.1", 0), PingHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def healthcheck(port: int, url_base: str = "", **extra_env: str) -> int:
    env = {**os.environ, "PARLARR_PORT": str(port), "PARLARR_URL_BASE": url_base, **extra_env}
    return subprocess.run(
        [sys.executable, str(SCRIPT)], env=env, capture_output=True, timeout=30, check=False
    ).returncode


@pytest.mark.parametrize(("ping_path", "url_base"), [("/ping", ""), ("/parlarr/ping", "/parlarr/")])
def test_healthcheck_pings_under_the_url_base(
    server: socketserver.TCPServer, ping_path: str, url_base: str
) -> None:
    server.ping_path = ping_path  # type: ignore[attr-defined]
    assert healthcheck(server.server_address[1], url_base) == 0


def test_healthcheck_fails_on_wrong_path(server: socketserver.TCPServer) -> None:
    server.ping_path = "/parlarr/ping"  # type: ignore[attr-defined]
    assert healthcheck(server.server_address[1]) == 1


def test_healthcheck_fails_when_nothing_listens(server: socketserver.TCPServer) -> None:
    port = server.server_address[1]
    server.shutdown()
    server.server_close()
    assert healthcheck(port) == 1


def test_healthcheck_ignores_proxy_variables(server: socketserver.TCPServer) -> None:
    """Docker injects HTTP_PROXY when the client sets a proxy; loopback must not use it."""
    server.ping_path = "/ping"  # type: ignore[attr-defined]
    proxy = "http://127.0.0.1:1"  # nothing listens on port 1: a proxied request fails at once
    env = {"http_proxy": proxy, "HTTP_PROXY": proxy, "no_proxy": "", "NO_PROXY": ""}
    assert healthcheck(server.server_address[1], **env) == 0

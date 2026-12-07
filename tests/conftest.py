"""Root test configuration (docs/design/04-testing.md section 5.1).

Area fixtures live in tests/plugins/*.py.
"""

from __future__ import annotations

import ipaddress
import os
import pkgutil
import socket
from collections.abc import Callable

import pytest

from tests.helpers import TESTS_DIR, Golden, has_ffmpeg, has_libass, require

pytest_plugins = [
    f"tests.plugins.{m.name}" for m in pkgutil.iter_modules([str(TESTS_DIR / "plugins")])
]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-golden", action="store_true", help="rewrite golden files from the current output"
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--update-golden") and os.environ.get("CI"):
        raise pytest.UsageError("--update-golden is refused when CI is set")


def pytest_runtest_setup(item: pytest.Item) -> None:
    if item.get_closest_marker("libass"):
        require("libass", has_libass(), "ffmpeg without libass")
    if item.get_closest_marker("postgres"):
        require(
            "postgres",
            bool(os.environ.get("PARLARR_TEST_POSTGRES_URL")),
            "PARLARR_TEST_POSTGRES_URL is not set",
        )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def ffmpeg() -> None:
    require("ffmpeg", has_ffmpeg(), "ffmpeg/ffprobe not installed")


class NetworkBlockedError(OSError):
    """An OSError, so socket.create_connection closes the socket before re-raising."""


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never leave the machine: only loopback connections and no real DNS lookups."""
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo

    def connect(self: socket.socket, address: object) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6):
            ip = _ip(str(address[0]))  # type: ignore[index]
            if ip is None or not ip.is_loopback:
                raise NetworkBlockedError(f"network access to {address!r} in a test")
        real_connect(self, address)  # type: ignore[arg-type]

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        name = host.decode() if isinstance(host, bytes) else host
        if isinstance(name, str) and name != "localhost" and _ip(name) is None:
            # gaierror, as for a name that does not exist, so code under test takes its normal
            # "cannot resolve" path; tests that need an answer use the fake_dns fixture.
            raise socket.gaierror(socket.EAI_NONAME, f"DNS lookup of {name!r} in a test")
        return real_getaddrinfo(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    # translate.cost caches whether a host is on the local network; every test starts empty.
    from parlarr.translate import cost

    monkeypatch.setattr(cost, "_local_servers", {})


@pytest.fixture
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, list[str]]], None]:
    """fake_dns({"nas.example": ["192.168.1.10"]}) makes getaddrinfo answer from the mapping."""

    def install(mapping: dict[str, list[str]]) -> None:
        def getaddrinfo(host: str, port: object, *args: object, **kwargs: object) -> list[tuple]:  # type: ignore[type-arg]
            if host not in mapping:
                raise socket.gaierror(socket.EAI_NONAME, f"fake_dns has no entry for {host}")
            result = []
            for addr in mapping[host]:
                family = socket.AF_INET6 if ":" in addr else socket.AF_INET
                sockaddr = (
                    (addr, port or 0, 0, 0) if family == socket.AF_INET6 else (addr, port or 0)
                )
                result.append((family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
            return result

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    return install


@pytest.fixture
def golden(request: pytest.FixtureRequest) -> Golden:
    return Golden(request)

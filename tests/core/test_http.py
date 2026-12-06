import asyncio
import contextlib
import functools
import ipaddress
import math
import shutil
import ssl
import subprocess
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx2
import pytest

from parlarr.core import http
from parlarr.core.http import BlockedDestinationError, OutboundPolicy, create_client, validate_url

pytestmark = pytest.mark.anyio

DEFAULT = OutboundPolicy()


def ok(body: bytes = b"ok") -> bytes:
    head = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    return head.encode() + body


def redirect(location: str) -> bytes:
    head = f"HTTP/1.1 302 Found\r\nLocation: {location}\r\nContent-Length: 0\r\n"
    return (head + "Connection: close\r\n\r\n").encode()


@contextlib.asynccontextmanager
async def http_server(
    respond: Callable[[str], bytes], tls: ssl.SSLContext | None = None
) -> AsyncIterator[tuple[int, list[str]]]:
    """A loopback HTTP/1.1 server on a free port that records each request head."""
    heads: list[str] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            heads.append(head)
            writer.write(respond(head))
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=tls)
    try:
        yield server.sockets[0].getsockname()[1], heads
    finally:
        server.close()
        await server.wait_closed()


def fake_resolver(*answers: list[str]) -> tuple[Callable[..., object], list[str]]:
    """A resolver that gives each answer in turn (the last one repeats) and logs the hosts."""
    calls: list[str] = []

    async def resolve(host: str, port: int) -> list[http.IPAddress]:
        calls.append(host)
        answer = answers[min(len(calls), len(answers)) - 1]
        return [ipaddress.ip_address(a) for a in answer]

    return resolve, calls


BLOCKED_BY_DEFAULT = [
    "169.254.169.254",  # cloud metadata (AWS, GCP, Azure, ...)
    "169.254.10.20",
    "fe80::1",
    "::ffff:169.254.169.254",  # IPv4-mapped IPv6
    "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
    "fd00:ec2::254",  # AWS IPv6 metadata
    "100.100.100.200",  # Alibaba metadata
    "168.63.129.16",  # Azure wire server
    "224.0.0.1",
    "ff02::1",
    "0.0.0.0",
    "0.1.2.3",
    "::",
    "255.255.255.255",
]
ALLOWED_BY_DEFAULT = [
    "127.0.0.1",
    "127.8.9.10",
    "::1",
    "10.0.0.5",
    "172.16.3.4",
    "192.168.1.10",
    "fd12:3456::1",
    "100.64.1.1",  # carrier-grade NAT / Tailscale
    "::ffff:192.168.1.10",
    "8.8.8.8",
    "2001:4860:4860::8888",
]


def literal(ip: str) -> str:
    return f"http://[{ip}]/" if ":" in ip else f"http://{ip}/"


@pytest.mark.parametrize("ip", BLOCKED_BY_DEFAULT)
async def test_blocked_destinations(ip: str) -> None:
    with pytest.raises(BlockedDestinationError):
        await validate_url(literal(ip), DEFAULT)


@pytest.mark.parametrize("ip", ALLOWED_BY_DEFAULT)
async def test_allowed_destinations(ip: str) -> None:
    assert await validate_url(literal(ip), DEFAULT) == [ipaddress.ip_address(ip)]


async def test_policy_flags() -> None:
    no_loopback = OutboundPolicy(allow_loopback=False)
    for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        with pytest.raises(BlockedDestinationError, match="loopback"):
            await validate_url(literal(ip), no_loopback)
    no_lan = OutboundPolicy(allow_private=False)
    for ip in ("10.1.2.3", "192.168.0.1", "fd12::1", "100.64.0.1"):
        with pytest.raises(BlockedDestinationError, match="private"):
            await validate_url(literal(ip), no_lan)
    link_local = OutboundPolicy(allow_link_local=True)
    for ip in ("169.254.169.254", "fe80::1", "fd00:ec2::254"):
        await validate_url(literal(ip), link_local)
    for ip in ("224.0.0.1", "0.0.0.0"):  # never allowed
        with pytest.raises(BlockedDestinationError):
            await validate_url(literal(ip), link_local)


@pytest.mark.parametrize("url", ["ftp://example.com/", "file:///etc/passwd", "gopher://x/"])
async def test_only_http_and_https(url: str) -> None:
    with pytest.raises(BlockedDestinationError, match="scheme"):
        await validate_url(url, DEFAULT)


async def test_url_without_host_is_blocked() -> None:
    with pytest.raises(BlockedDestinationError, match="no host"):
        await validate_url("http:///path", DEFAULT)


async def test_every_resolved_address_must_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    resolve, _ = fake_resolver(["93.184.215.14", "169.254.169.254"])
    monkeypatch.setattr(http, "_resolve", resolve)
    with pytest.raises(BlockedDestinationError, match=r"169\.254\.169\.254"):
        await validate_url("https://mixed.example/", DEFAULT)


async def test_real_resolution_of_localhost() -> None:
    addresses = await validate_url("http://localhost:9797/ping", DEFAULT)
    assert addresses and all(a.is_loopback for a in addresses)
    with pytest.raises(BlockedDestinationError):
        await validate_url("http://localhost/", OutboundPolicy(allow_loopback=False))


async def test_unresolvable_host_is_a_connect_error(
    fake_dns: Callable[[dict[str, list[str]]], None],
) -> None:
    fake_dns({})  # no real DNS lookups in tests (docs/design/04-testing.md section 0)
    with pytest.raises(httpx2.ConnectError, match="cannot resolve"):
        await validate_url("http://does-not-exist.invalid/", DEFAULT)


async def test_empty_resolution_is_a_connect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http, "_resolve", fake_resolver([])[0])
    with pytest.raises(httpx2.ConnectError, match="cannot resolve"):
        await validate_url("http://empty.example/", DEFAULT)


@pytest.mark.parametrize("timeout", [None, httpx2.Timeout(5.0, pool=None)])
async def test_timeout_is_mandatory(timeout: httpx2.Timeout | None) -> None:
    with pytest.raises(ValueError, match="finite"):
        create_client(DEFAULT, timeout=timeout)


async def test_per_request_timeout_cannot_be_disabled() -> None:
    async with create_client(DEFAULT, timeout=5) as client:
        with pytest.raises(ValueError, match="finite"):
            await client.get("http://127.0.0.1:9/", timeout=None)


async def test_client_ignores_environment_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://169.254.169.254:3128")
    monkeypatch.setenv("ALL_PROXY", "http://169.254.169.254:3128")
    async with http_server(lambda _: ok()) as (port, heads):
        async with create_client(DEFAULT, timeout=5) as client:
            response = await client.get(f"http://127.0.0.1:{port}/direct")
    assert response.text == "ok"
    assert heads[0].startswith("GET /direct ")


async def test_dns_rebinding_cannot_redirect_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The vetted address is the one connected to: a second, different DNS answer is never used
    for that request, and the next request is checked against the new answer."""
    resolve, calls = fake_resolver(["127.0.0.1"], ["169.254.169.254"])
    monkeypatch.setattr(http, "_resolve", resolve)
    async with http_server(lambda _: ok(b"vetted")) as (port, heads):
        async with create_client(DEFAULT, timeout=5, base_url=f"http://rebind.test:{port}") as c:
            response = await c.get("/first")
            assert response.text == "vetted"
            assert calls == ["rebind.test"]  # resolved once; the OS never resolved it again
            assert f"Host: rebind.test:{port}\r\n" in heads[0]
            assert str(response.request.url) == f"http://rebind.test:{port}/first"
            with pytest.raises(BlockedDestinationError, match="link-local") as info:
                await c.get("/second")
    assert info.value.request.url.host == "rebind.test"
    assert len(heads) == 1


async def test_redirect_hops_are_validated() -> None:
    def respond(head: str) -> bytes:
        if head.startswith("GET /hop "):
            return redirect("/final")
        if head.startswith("GET /final "):
            return ok(b"final")
        return redirect("http://169.254.169.254/latest/meta-data/")

    async with http_server(respond) as (port, heads):
        async with create_client(DEFAULT, timeout=5, base_url=f"http://127.0.0.1:{port}") as c:
            followed = await c.get("/hop", follow_redirects=True)
            assert followed.text == "final"
            not_followed = await c.get("/evil")
            assert not_followed.status_code == 302  # redirects are opt-in
            with pytest.raises(BlockedDestinationError, match="link-local"):
                await c.get("/evil", follow_redirects=True)
    assert [h.split()[1] for h in heads] == ["/hop", "/final", "/evil", "/evil"]


async def test_cross_origin_redirect_drops_credential_headers() -> None:
    """localhost and 127.0.0.1 are different origins on the same server."""

    def respond(head: str) -> bytes:
        if head.startswith("GET /same "):
            return redirect("/final")
        if head.startswith("GET /cross "):
            port = head.split("Host: ", 1)[1].split("\r\n", 1)[0].rsplit(":", 1)[1]
            return redirect(f"http://127.0.0.1:{port}/final")
        return ok()

    secrets = {"X-Api-Key": "arrkey", "Authorization": "Bearer tok", "Proxy-Authorization": "p"}
    async with http_server(respond) as (port, heads):
        base = f"http://localhost:{port}"
        async with create_client(DEFAULT, timeout=5, base_url=base, headers=secrets) as c:
            await c.get("/same", follow_redirects=True)
            await c.get("/cross", follow_redirects=True)
    same_hop, cross_hop = heads[1].lower(), heads[3].lower()
    assert all(f"{name.lower()}: " in same_hop for name in secrets)  # same origin keeps them
    assert heads[3].startswith("GET /final ")
    assert f"host: 127.0.0.1:{port}" in cross_hop
    assert not any(f"{name.lower()}: " in cross_hop for name in secrets)


async def test_slow_dns_hits_the_connect_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(host: str, port: int) -> list[http.IPAddress]:
        await asyncio.sleep(10)
        raise AssertionError("unreachable")

    monkeypatch.setattr(http, "_resolve", slow)
    async with create_client(DEFAULT, timeout=httpx2.Timeout(5.0, connect=0.05)) as client:
        with pytest.raises(httpx2.ConnectTimeout, match=r"slow\.example"):
            await client.get("http://slow.example/")


class RecordingPool:
    """Stands in for httpx2.AsyncHTTPTransport and records what the pinned transport sends."""

    instances: list[RecordingPool]

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.requests: list[httpx2.Request] = []
        self.closed = False
        RecordingPool.instances.append(self)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.host.startswith("2606:"):
            raise httpx2.ConnectError("network unreachable", request=request)
        return httpx2.Response(200, text="pooled")

    async def aclose(self) -> None:
        self.closed = True


async def test_connects_to_the_ip_with_original_host_and_sni(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    RecordingPool.instances = []
    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", RecordingPool)
    resolve, _ = fake_resolver(["2606:4700::1", "93.184.215.14"])
    monkeypatch.setattr(http, "_resolve", resolve)
    client = create_client(DEFAULT, timeout=5, headers={"X-Api-Key": "k"})
    response = await client.get("https://api.example.com/v1/models?x=1")
    await client.get("https://other.example.org/")
    await client.get("https://api.example.com/again")
    await client.aclose()

    assert response.text == "pooled"
    assert str(response.request.url) == "https://api.example.com/v1/models?x=1"
    first, second = RecordingPool.instances
    assert first.kwargs == {"trust_env": False}
    ipv6, ipv4 = first.requests[:2]  # IPv6 failed to connect, IPv4 is the fallback
    assert str(ipv6.url) == "https://[2606:4700::1]/v1/models?x=1"
    assert str(ipv4.url) == "https://93.184.215.14/v1/models?x=1"
    assert ipv4.headers["Host"] == "api.example.com"
    assert ipv4.headers["X-Api-Key"] == "k"
    assert ipv4.extensions["sni_hostname"] == "api.example.com"
    assert ipv4.extensions["timeout"]["read"] == 5
    assert len(first.requests) == 4  # one pool per hostname, reused for the same host
    assert [r.extensions["sni_hostname"] for r in second.requests] == ["other.example.org"] * 2
    assert first.closed and second.closed


async def test_all_addresses_failing_raises_the_connect_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    RecordingPool.instances = []
    monkeypatch.setattr(httpx2, "AsyncHTTPTransport", RecordingPool)
    monkeypatch.setattr(http, "_resolve", fake_resolver(["2606:4700::1", "2606:4700::2"])[0])
    async with create_client(DEFAULT, timeout=5) as client:
        with pytest.raises(httpx2.ConnectError, match="unreachable"):
            await client.get("https://v6only.example/")
    assert len(RecordingPool.instances[0].requests) == 2


@pytest.fixture
def tls_files(tmp_path: Path) -> tuple[Path, Path]:
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        + ["-keyout", str(key), "-out", str(cert), "-subj", "/CN=parlarr.test"]
        + ["-addext", "subjectAltName=DNS:parlarr.test"],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.mark.integration
async def test_tls_uses_the_original_hostname_for_sni_and_certificate(
    monkeypatch: pytest.MonkeyPatch, tls_files: tuple[Path, Path]
) -> None:
    cert, key = tls_files
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert, key)
    server_names: list[str | None] = []
    server_ctx.sni_callback = lambda _sock, name, _ctx: server_names.append(name)
    client_ctx = ssl.create_default_context(cafile=str(cert))
    client_ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # a bare self-signed test certificate
    original = httpx2.AsyncHTTPTransport
    monkeypatch.setattr(
        httpx2, "AsyncHTTPTransport", functools.partial(original, verify=client_ctx)
    )
    monkeypatch.setattr(http, "_resolve", fake_resolver(["127.0.0.1"])[0])

    async with http_server(lambda _: ok(b"tls"), tls=server_ctx) as (port, heads):
        async with create_client(DEFAULT, timeout=5) as client:
            response = await client.get(f"https://parlarr.test:{port}/secure")
    assert response.text == "tls"
    assert server_names == ["parlarr.test"]
    assert f"Host: parlarr.test:{port}\r\n" in heads[0]


def chunked(body: bytes, extra_headers: str = "") -> bytes:
    """A 200 without Content-Length: the body arrives in 1 KiB chunks."""
    head = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
    head += f"{extra_headers}Connection: close\r\n\r\n"
    parts = [body[n : n + 1024] for n in range(0, len(body), 1024)]
    return head.encode() + b"".join(b"%x\r\n%s\r\n" % (len(p), p) for p in parts) + b"0\r\n\r\n"


async def test_response_size_cap() -> None:
    def respond(head: str) -> bytes:
        if head.startswith("GET /small "):
            return chunked(b"x" * 4096)
        if head.startswith("GET /declared "):
            return ok(b"x" * 4097)
        if head.startswith("GET /gzip "):
            return chunked(b"x" * 10, "Content-Encoding: gzip\r\n")
        return chunked(b"x" * 4097)

    async with http_server(respond) as (port, heads):
        base = f"http://127.0.0.1:{port}"
        async with create_client(DEFAULT, timeout=5, base_url=base, max_response_bytes=4096) as c:
            assert len((await c.get("/small")).content) == 4096
            for path, message in [
                ("/declared", "larger than 4096 bytes"),
                ("/streamed", "larger than 4096 bytes"),
                ("/gzip", "compressed"),
            ]:
                with pytest.raises(http.ResponseTooLargeError, match=message):
                    await c.get(path)
    assert all("accept-encoding: identity" in h.lower() for h in heads)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("2", 2.0),
        ("0.5", 0.5),
        ("0", 0.0),
        ("soon", None),
        # Issue #111: non-finite and negative values are invalid, never a delay to sleep.
        ("nan", None),
        ("NaN", None),
        ("inf", None),
        ("-inf", None),
        ("1e400", None),  # overflows to infinity
        ("-3", None),
        ("-0.5", None),
        ("Thu, 01 Jan 1970 00:00:00 GMT", 0.0),  # a date in the past: retry now
        ("Thu, 01 Jan 1970 00:00:00 -0000", 0.0),  # a naive date is UTC, not a TypeError
    ],
)
def test_parse_retry_after(value: str | None, expected: float | None) -> None:
    assert http.parse_retry_after(value) == expected


def test_parse_retry_after_future_date() -> None:
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 25 <= (http.parse_retry_after(later) or 0) <= 30


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (5.0, 5.0),
        (0.0, 0.0),
        (1000.0, 60.0),
        (-1.0, 0.0),
        (math.inf, 60.0),
        (-math.inf, 0.0),
        (math.nan, 60.0),  # issue #111: anyio.sleep(nan) raises ValueError
    ],
)
def test_clamp_delay(seconds: float, expected: float) -> None:
    assert http.clamp_delay(seconds, 60.0) == expected

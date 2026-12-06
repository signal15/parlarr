"""Outbound HTTP with a destination policy (SSRF guard). Every outbound request goes through here.

The client's transport resolves the host once per request, checks every address against the
policy and then connects to a vetted address itself: the request URL carries the IP, while the
Host header and the TLS server name (SNI, also used for certificate checks) keep the original
hostname. A DNS answer that changes between the check and the connect (DNS rebinding) therefore
cannot redirect the connection. Redirect hops are new requests through the same transport, so
each hop is checked too.

The client library is ``httpx2``, the maintained continuation of httpx that the Anthropic SDK
requires for its ``http_client`` argument.
"""

import asyncio
import ipaddress
import math
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx2

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")
_BROADCAST = ipaddress.ip_address("255.255.255.255")
_SHARED = ipaddress.ip_network("100.64.0.0/10")  # carrier-grade NAT; Tailscale uses it as a LAN
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Cloud metadata endpoints outside 169.254.0.0/16 (AWS IPv6, Alibaba, Azure wire server).
_METADATA = frozenset(
    ipaddress.ip_address(a) for a in ("fd00:ec2::254", "100.100.100.200", "168.63.129.16")
)


class BlockedDestinationError(httpx2.TransportError):
    """The URL or one of its resolved addresses is not allowed by the outbound policy."""


class ResponseTooLargeError(httpx2.TransportError):
    """A response body is larger than the client's ``max_response_bytes``, or is compressed
    although the client asked for an uncompressed body."""


class _CappedStream(httpx2.AsyncByteStream):
    """Raises ResponseTooLargeError as soon as more than ``limit`` bytes have arrived."""

    def __init__(self, stream: httpx2.AsyncByteStream, limit: int, request: httpx2.Request):
        self._stream, self._limit, self._request = stream, limit, request

    async def __aiter__(self) -> AsyncIterator[bytes]:
        total = 0
        async for chunk in self._stream:
            total += len(chunk)
            if total > self._limit:
                raise ResponseTooLargeError(
                    f"response body is larger than {self._limit} bytes", request=self._request
                )
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


@dataclass(frozen=True, slots=True)
class OutboundPolicy:
    """Which destinations a connection may reach. Public addresses are always allowed;
    multicast, broadcast and unspecified addresses never are."""

    allow_link_local: bool = False  # also covers cloud metadata endpoints
    allow_loopback: bool = True
    allow_private: bool = True  # RFC 1918, IPv6 ULA and carrier-grade NAT (the LAN)


def _blocked_reason(ip: IPAddress, policy: OutboundPolicy) -> str | None:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip.is_multicast or ip.is_unspecified or ip in _THIS_NETWORK or ip == _BROADCAST:
        return "multicast, broadcast or unspecified"
    if ip.is_link_local or ip in _METADATA:
        return None if policy.allow_link_local else "link-local or cloud metadata"
    if ip.is_loopback:
        return None if policy.allow_loopback else "loopback"
    if ip.is_private or ip in _SHARED:
        return None if policy.allow_private else "private network"
    return None


async def _resolve(host: str, port: int) -> list[IPAddress]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise httpx2.ConnectError(f"cannot resolve {host}: {exc.strerror}") from exc
    return list(dict.fromkeys(ipaddress.ip_address(info[4][0]) for info in infos))


async def validate_url(url: str | httpx2.URL, policy: OutboundPolicy) -> list[IPAddress]:
    """Check ``url`` against ``policy`` and return its vetted addresses in connect order.

    Only http and https are allowed, and every address the host resolves to must pass.
    Raises ``BlockedDestinationError``; an unresolvable host raises ``httpx2.ConnectError``.
    """
    parsed = httpx2.URL(url)
    if parsed.scheme not in ("http", "https"):
        raise BlockedDestinationError(f"scheme {parsed.scheme!r} is not allowed")
    host = parsed.raw_host.decode("ascii")
    if not host:
        raise BlockedDestinationError("URL has no host")
    try:
        addresses: list[IPAddress] = [ipaddress.ip_address(host)]
    except ValueError:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = await _resolve(host, port)
    if not addresses:
        raise httpx2.ConnectError(f"cannot resolve {host}")
    for address in addresses:
        if reason := _blocked_reason(address, policy):
            raise BlockedDestinationError(f"{host} ({address}) is a {reason} address")
    return addresses


def _require_timeouts(timeout: dict[str, Any]) -> None:
    if any(timeout.get(k) is None for k in ("connect", "read", "write", "pool")):
        raise ValueError("outbound requests need finite connect, read, write and pool timeouts")


def _pin(request: httpx2.Request, address: IPAddress, host: str) -> httpx2.Request:
    return httpx2.Request(
        request.method,
        request.url.copy_with(host=str(address)),
        headers=request.headers,  # keeps the original Host header
        stream=request.stream,
        extensions={**request.extensions, "sni_hostname": host},
    )


class _PinnedTransport(httpx2.AsyncBaseTransport):
    def __init__(self, policy: OutboundPolicy, max_response_bytes: int | None = None) -> None:
        self._policy = policy
        self._max_response_bytes = max_response_bytes
        # One pool per hostname: pools are keyed by IP, and a connection opened with one TLS
        # server name must never carry requests for another host on the same IP.
        self._pools: dict[str, httpx2.AsyncHTTPTransport] = {}

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        timeout = request.extensions.get("timeout", {})
        _require_timeouts(timeout)
        host = request.url.raw_host.decode("ascii")
        try:
            async with asyncio.timeout(timeout["connect"]):
                addresses = await validate_url(request.url, self._policy)
        except TimeoutError as exc:
            raise httpx2.ConnectTimeout(f"resolving {host} timed out", request=request) from exc
        except httpx2.TransportError as exc:
            exc.request = request
            raise
        pool = self._pools.get(host)
        if pool is None:
            pool = self._pools[host] = httpx2.AsyncHTTPTransport(trust_env=False)
        if self._max_response_bytes is not None:
            # The cap counts wire bytes, so ask for an uncompressed body (a small compressed
            # body could otherwise expand without limit when decoded).
            request.headers["Accept-Encoding"] = "identity"
        for address in addresses[:-1]:  # fall back across addresses, e.g. IPv6 then IPv4
            try:
                response = await pool.handle_async_request(_pin(request, address, host))
                break
            except httpx2.ConnectError:
                continue
        else:
            response = await pool.handle_async_request(_pin(request, addresses[-1], host))
        return await self._cap(response, request)

    async def _cap(self, response: httpx2.Response, request: httpx2.Request) -> httpx2.Response:
        limit = self._max_response_bytes
        if limit is None:
            return response
        problem = None
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            problem = "response body is compressed although an uncompressed body was asked for"
        elif int(response.headers.get("content-length") or 0) > limit:
            problem = f"response body is larger than {limit} bytes"
        if problem is not None:
            await response.aclose()
            raise ResponseTooLargeError(problem, request=request)
        if isinstance(response.stream, httpx2.AsyncByteStream):
            response.stream = _CappedStream(response.stream, limit, request)
        return response

    async def aclose(self) -> None:
        for pool in self._pools.values():
            await pool.aclose()
        self._pools.clear()


class _Client(httpx2.AsyncClient):
    """httpx2 strips only Authorization on a cross-origin redirect; drop the other credential
    headers too, so an *arr or Anthropic API key never reaches a different origin."""

    def _redirect_headers(
        self, request: httpx2.Request, url: httpx2.URL, method: str
    ) -> httpx2.Headers:
        headers = super()._redirect_headers(request, url, method)
        if url.origin != request.url.origin:
            for name in ("X-Api-Key", "Proxy-Authorization"):
                headers.pop(name, None)
        return headers


def create_client(
    policy: OutboundPolicy,
    *,
    timeout: float | httpx2.Timeout,
    headers: dict[str, str] | None = None,
    base_url: str | None = None,
    max_response_bytes: int | None = None,
) -> httpx2.AsyncClient:
    """An ``httpx2.AsyncClient`` that enforces ``policy`` on every request and redirect hop.

    ``timeout`` is mandatory and must be finite; per-request overrides are checked as well.
    Environment proxies are ignored, since a proxy would bypass the address check.
    Redirects are off by default; pass ``follow_redirects=True`` per request to follow them.
    A redirect to another origin drops X-Api-Key and Proxy-Authorization; httpx2 drops
    Authorization as well, except on an http to https upgrade of the same host.
    With ``max_response_bytes``, a larger response body raises ``ResponseTooLargeError`` while
    it is read (or at once when Content-Length says so); such a client asks for uncompressed
    bodies and rejects compressed ones.
    """
    limits = httpx2.Timeout(timeout)
    _require_timeouts(limits.as_dict())
    return _Client(
        transport=_PinnedTransport(policy, max_response_bytes),
        timeout=limits,
        headers=headers,
        base_url=base_url or "",
        trust_env=False,
    )


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a ``Retry-After`` value: delta seconds or an HTTP date (a past date is 0).
    None when absent or invalid: NaN, infinite and negative numbers are rejected, so a hostile
    or broken server cannot make a retry loop sleep NaN seconds or forever (issue #111)."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except TypeError, ValueError:
            return None
        if when.tzinfo is None:  # a "-0000" zone: UTC, RFC 5322 section 3.3
            when = when.replace(tzinfo=UTC)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def clamp_delay(seconds: float, cap: float) -> float:
    """A retry delay that is safe to sleep: between 0 and ``cap``; NaN becomes ``cap``."""
    return cap if math.isnan(seconds) else min(max(seconds, 0.0), cap)

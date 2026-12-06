"""Authentication (brief D10, 01-architecture.md section 12).

API key for ``/api/v1``; a UI session (forms cookie or HTTP Basic, or the local-address bypass)
only unlocks the SPA shell, ``/initialize.json`` and ``/logout``. Auth state is cached in
memory; the CLI changes it in the database and a running server picks it up on restart.
"""

import asyncio
import base64
import functools
import hashlib
import hmac
import ipaddress
import logging
import secrets
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection
from starlette.responses import Response

from parlarr.core import redact
from parlarr.core.errors import Forbidden, RateLimited, Unauthorized
from parlarr.db.models.core import AppState, User
from parlarr.db.session import session_scope
from parlarr.settings.sections.general import GeneralSettings

log = logging.getLogger(__name__)

SESSION_COOKIE = "parlarr_session"
NON_REMEMBERED_SESSION_S = 24 * 3600
RATE_LIMIT_FAILURES = 10
RATE_LIMIT_WINDOW_S = 300.0
RATE_LIMIT_MAX_KEYS = 10_000
# Headers a reverse proxy or port forwarder adds; from an untrusted peer they make it non-local.
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip")
_MAX_PROXY_WARNINGS = 100  # bounded: an IPv6 peer can rotate addresses
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
_SCRYPT_MAXMEM = 256 * 1024 * 1024
# Each scrypt call uses about 32 MiB; two workers bound memory on a low-power host.
_SCRYPT_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="scrypt")

LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",  # RFC 1918
        "127.0.0.0/8",
        "::1/128",  # loopback
        "169.254.0.0/16",
        "fe80::/10",  # link-local
        "fc00::/7",  # ULA
    )
)
# Port forwarders: every client they pass on, even one from the internet, arrives from their
# address. Docker Desktop delivers published-port traffic from its default 192.168.65.0/24; Docker
# (docker-proxy for hairpin and IPv6-to-IPv4 traffic), rootless Podman and NAT routers that
# masquerade forwarded ports deliver it from the default gateway.
DOCKER_DESKTOP_NETWORK = ipaddress.ip_network("192.168.65.0/24")
ROUTE_FILES = ("/proc/net/route", "/proc/net/ipv6_route")


def now() -> float:
    """Wall clock (session expiry); tests monkeypatch it."""
    return time.time()


def monotonic() -> float:
    """Monotonic clock (rate-limit window); tests monkeypatch it."""
    return time.monotonic()


# --- passwords (stdlib scrypt) ---


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=_SCRYPT_MAXMEM
    )
    b64 = base64.b64encode
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${b64(salt).decode()}${b64(digest).decode()}"


# Verifies nothing (all-zero digest) but costs the same as a real check.
_DUMMY_HASH = f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${'A' * 22}==${'A' * 86}=="


async def to_thread_hash(password: str) -> str:
    """``hash_password`` off the event loop (scrypt takes tens of milliseconds)."""
    return await asyncio.get_running_loop().run_in_executor(_SCRYPT_POOL, hash_password, password)


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=_SCRYPT_MAXMEM,
            dklen=len(expected),
        )
    except ValueError:  # includes binascii.Error and UnicodeDecodeError
        return False
    return scheme == "scrypt" and hmac.compare_digest(actual, expected)


# --- state ---


@dataclass
class UserInfo:
    id: int
    username: str
    password_hash: str
    session_epoch: int = 0


@dataclass
class AuthState:
    api_key: str
    session_secret: str
    instance_id: str
    wizard_completed: bool
    user: UserInfo | None
    setup_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def setup_required(self) -> bool:
        return self.user is None


def new_api_key() -> str:
    return secrets.token_hex(16)  # 32 lowercase hex characters


async def _put_app_state(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(AppState, key)
    if row is None:
        session.add(AppState(key=key, value=value))
    else:
        row.value = value


async def set_app_state(key: str, value: str) -> None:
    async with session_scope() as session:
        await _put_app_state(session, key, value)


async def load_state() -> AuthState:
    """Read ``app_state`` and the user; create the API key, session secret and instance id on
    first run. Registers the secrets with ``core.redact``."""
    defaults: dict[str, Callable[[], str]] = {
        "api_key": new_api_key,
        "session_secret": lambda: secrets.token_hex(32),
        "instance_id": lambda: str(uuid.uuid4()),
        "setup_wizard_completed": lambda: "false",
    }
    async with session_scope() as session:
        rows = {row.key: row.value for row in await session.scalars(sa.select(AppState))}
        for key, make in defaults.items():
            if key not in rows:
                rows[key] = make()
                session.add(AppState(key=key, value=rows[key]))
        # Registered before the commit: SQL debug logging would show the new values.
        redact.register_secret(rows["api_key"])
        redact.register_secret(rows["session_secret"])
        user = await session.scalar(sa.select(User).order_by(User.id).limit(1))
        if user is not None:
            redact.register_secret(user.password_hash)
    return AuthState(
        api_key=rows["api_key"],
        session_secret=rows["session_secret"],
        instance_id=rows["instance_id"],
        wizard_completed=rows["setup_wizard_completed"] == "true",
        user=_info(user) if user else None,
    )


async def regenerate_api_key(state: AuthState | None = None) -> str:
    key = new_api_key()
    redact.register_secret(key)
    await set_app_state("api_key", key)
    if state is not None:
        state.api_key = key
    return key


def _info(user: User) -> UserInfo:
    return UserInfo(user.id, user.username, user.password_hash, user.session_epoch)


async def save_user(username: str, password_hash: str) -> UserInfo:
    """Create the single user, or update it when one exists. A new password increments
    ``session_epoch``, which revokes every session cookie issued before it."""
    redact.register_secret(password_hash)
    async with session_scope() as session:
        user = await session.scalar(sa.select(User).order_by(User.id).limit(1))
        if user is None:
            user = User(username=username, password_hash=password_hash, session_epoch=0)
            session.add(user)
        else:
            if user.password_hash != password_hash:
                user.session_epoch += 1
            user.username, user.password_hash = username, password_hash
        await session.flush()
        return _info(user)


async def delete_users() -> int:
    """Delete the UI user (``parlarr auth reset``). The session secret is rotated as well: the
    next user may get the same id and epoch, and no cookie issued before the reset may match."""
    secret = secrets.token_hex(32)
    redact.register_secret(secret)
    async with session_scope() as session:  # one transaction: no reset without a new secret
        result = await session.execute(sa.delete(User))
        removed = int(getattr(result, "rowcount", 0) or 0)
        await _put_app_state(session, "session_secret", secret)
    return removed


# --- sessions (HMAC-SHA256 signed cookie: user id, session epoch, expiry) ---


def _sign(state: AuthState, payload: str) -> str:
    return hmac.new(state.session_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_session(state: AuthState, user: UserInfo, lifetime_s: int) -> str:
    payload = f"{user.id}.{user.session_epoch}.{int(now()) + lifetime_s}"
    return f"{payload}.{_sign(state, payload)}"


def session_valid(state: AuthState, cookie: str | None) -> bool:
    if not cookie or state.user is None:
        return False
    payload, _, signature = cookie.rpartition(".")
    # Bytes, not str: compare_digest raises TypeError on non-ASCII str, and Starlette decodes
    # cookies as latin-1, so a forged cookie could otherwise cause a 500.
    expected = _sign(state, payload).encode()
    if not hmac.compare_digest(expected, signature.encode("utf-8", "surrogateescape")):
        return False
    parts = payload.split(".")
    if len(parts) != 3:
        return False
    user_id, epoch, expires = parts
    return (
        user_id == str(state.user.id)
        and epoch == str(state.user.session_epoch)
        and expires.isdigit()
        and int(expires) > now()
    )


def set_session_cookie(
    response: Response,
    conn: HTTPConnection,
    state: AuthState,
    user: UserInfo,
    general: GeneralSettings,
    *,
    remember: bool,
    url_base: str,
) -> None:
    """``parlarr_session``: HttpOnly, SameSite=Strict, Secure over HTTPS, path = URL base.
    "Remember me" makes it persistent for ``general.session_days``; otherwise it is a browser
    session cookie that the server also expires after a day."""
    lifetime = general.session_days * 86400 if remember else NON_REMEMBERED_SESSION_S
    response.set_cookie(
        SESSION_COOKIE,
        make_session(state, user, lifetime),
        max_age=lifetime if remember else None,
        path=url_base or "/",
        secure=is_https(conn, general),
        httponly=True,
        samesite="strict",
    )


# --- client address ---


def _ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(value.strip().split("%")[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _trusted(value: str, general: GeneralSettings) -> bool:
    ip = _ip(value)
    return ip is not None and any(
        ip in ipaddress.ip_network(net, strict=False) for net in general.trusted_proxies
    )


# Peers that sent proxy headers without being trusted proxies, since start-up; exported as
# api/deps.py UNTRUSTED_PROXY_PEERS (02-contracts.md section 10).
UNTRUSTED_PROXY_PEERS: set[str] = set()
# Port forwarders refused the local-address bypass since start-up (the "auth" health source).
FORWARDER_PEERS: set[str] = set()


def _peer(conn: HTTPConnection) -> str:
    return conn.client.host if conn.client else ""


def _untrusted_proxy_headers(conn: HTTPConnection, general: GeneralSettings) -> bool:
    """True when a peer that is not a trusted proxy sent proxy headers (logged once per peer)."""
    peer = _peer(conn)
    if _trusted(peer, general) or not any(name in conn.headers for name in PROXY_HEADERS):
        return False
    if peer not in UNTRUSTED_PROXY_PEERS and len(UNTRUSTED_PROXY_PEERS) < _MAX_PROXY_WARNINGS:
        UNTRUSTED_PROXY_PEERS.add(peer)
        log.warning("proxy headers from untrusted peer %s; add it to trusted proxies", peer)
    return True


def client_address(conn: HTTPConnection, general: GeneralSettings) -> str | None:
    """The client's address: the direct peer, or behind a trusted proxy the rightmost
    ``X-Forwarded-For`` address not in ``trusted_proxies`` (the leftmost when all are; addresses
    left of it come from the client). ``None`` (unknown, never local) when a trusted proxy sends
    no ``X-Forwarded-For`` or the chosen value is not an IP address: falling back to the proxy's
    own address would make every client look local (01-architecture.md section 12)."""
    peer = _peer(conn)
    if not _trusted(peer, general):
        _untrusted_proxy_headers(conn, general)
        return peer
    hops = ",".join(conn.headers.getlist("x-forwarded-for")).split(",")
    hops = [hop.strip() for hop in hops if hop.strip()]
    chosen = next((hop for hop in reversed(hops) if not _trusted(hop, general)), None)
    if chosen is None and hops:
        chosen = hops[0]
    return chosen if chosen is not None and _ip(chosen) is not None else None


def client_ip(conn: HTTPConnection, general: GeneralSettings) -> str:
    """The rate-limit address: the client address, or the direct peer when it is unknown."""
    return client_address(conn, general) or _peer(conn)


def is_https(conn: HTTPConnection, general: GeneralSettings) -> bool:
    if conn.url.scheme in ("https", "wss"):
        return True
    peer = conn.client.host if conn.client else ""
    proto = conn.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" and _trusted(peer, general)


def is_local(address: str) -> bool:
    ip = _ip(address)
    return ip is not None and any(ip in net for net in LOCAL_NETWORKS)


@functools.cache
def default_gateways(
    route_files: tuple[str, ...],
) -> frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """The default gateways in the kernel routing tables (``/proc/net/route``: little-endian
    hex IPv4; ``/proc/net/ipv6_route``: hex IPv6). Empty where they cannot be read (macOS)."""
    found: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for path in route_files:
        try:
            with open(path, encoding="ascii") as file:
                lines = file.read().splitlines()
        except OSError, UnicodeDecodeError:
            continue
        for fields in (line.split() for line in lines):
            try:
                if len(fields) >= 8 and fields[1] == "00000000" and fields[7] == "00000000":
                    found.add(ipaddress.IPv4Address(int(fields[2], 16).to_bytes(4, "little")))
                elif len(fields) == 10 and int(fields[0], 16) == 0 and fields[1] == "00":
                    found.add(ipaddress.IPv6Address(bytes.fromhex(fields[4])))
            except ValueError:  # the IPv4 header line, or a malformed one
                continue
    return frozenset(ip for ip in found if not ip.is_unspecified)


def forwarder_refused(address: str, general: GeneralSettings) -> bool:
    """The address is a port forwarder (Docker Desktop's network or a default gateway) that the
    user has not listed in ``trusted_forwarders``: the local-address bypass does not apply."""
    ip = _ip(address)
    if ip is None:
        return False
    forwarder = ip in DOCKER_DESKTOP_NETWORK or ip in default_gateways(ROUTE_FILES)
    return forwarder and not any(
        ip in ipaddress.ip_network(net, strict=False) for net in general.trusted_forwarders
    )


def effective_host(conn: HTTPConnection, general: GeneralSettings) -> str | None:
    """The host (with port) the browser used: ``Host`` from an untrusted peer; behind a trusted
    proxy the last ``X-Forwarded-Host`` value, else the ``host=`` of the last ``Forwarded``
    element (the nearest proxy wrote the last one; earlier ones may come from the client), and
    ``None`` when it sends neither: the rewritten ``Host`` is never used (01-architecture.md
    section 12, D-A24)."""
    if not _trusted(_peer(conn), general):
        return conn.headers.get("host", "")
    values = ",".join(conn.headers.getlist("x-forwarded-host")).split(",")
    forwarded = values[-1].strip()
    if not forwarded:
        element = ",".join(conn.headers.getlist("forwarded")).split(",")[-1]
        for pair in element.split(";"):
            name, _, value = pair.strip().partition("=")
            if name.lower() == "host":
                forwarded = value.strip('"')
    return forwarded or None


def _hostname(host: str) -> str:
    """A host header value without port, lower case, without a trailing dot."""
    host = host.strip().lower()
    host = host[1:].partition("]")[0] if host.startswith("[") else host.partition(":")[0]
    return host.rstrip(".")


def host_allowed(conn: HTTPConnection, general: GeneralSettings) -> bool:
    """DNS-rebinding guard: the effective host is an IP literal, ``localhost`` or a name in
    ``allowed_hosts``."""
    host = effective_host(conn, general)
    if host is None:
        return False
    name = _hostname(host)
    return name == "localhost" or _ip(name) is not None or name in general.allowed_hosts


def is_local_request(conn: HTTPConnection, general: GeneralSettings) -> bool:
    """The local-address bypass applies: local client address, allowed effective host, no
    proxy header unless the peer is a trusted proxy (01-architecture.md section 12), and the
    client address is not an untrusted port forwarder (recorded and logged once per address)."""
    ip = client_address(conn, general)
    if ip is None or _untrusted_proxy_headers(conn, general):
        return False
    if not (host_allowed(conn, general) and is_local(ip)):
        return False
    if not forwarder_refused(ip, general):
        return True
    ip = str(_ip(ip))  # one entry for 172.17.0.1 and ::ffff:172.17.0.1
    if ip not in FORWARDER_PEERS and len(FORWARDER_PEERS) < _MAX_PROXY_WARNINGS:
        FORWARDER_PEERS.add(ip)
        log.warning(
            "local-address bypass refused for %s, a port forwarder (Docker Desktop or the default "
            "gateway); add it to trusted port forwarders only if Parlarr's port is not reachable "
            "from outside your network",
            ip,
        )
    return False


def check_same_origin(conn: HTTPConnection, general: GeneralSettings) -> None:
    """Refuse cross-site posts. ``Sec-Fetch-Site``, when present, alone decides (browsers set
    it and a host-rewriting proxy does not change it); without it, an ``Origin`` is refused
    when there is no effective host or its host and port differ from the effective host's."""
    site = conn.headers.get("sec-fetch-site")
    if site is not None:
        allowed = site in ("same-origin", "none")
    else:
        origin, host = conn.headers.get("origin"), effective_host(conn, general)
        allowed = origin is None or (host is not None and _same_origin(origin, host))
    if not allowed:
        raise Forbidden("Cross-site request refused")


def _same_origin(origin: str, host_header: str) -> bool:
    try:
        source, target = urlsplit(origin), urlsplit(f"//{host_header}")
        default = {"http": 80, "https": 443}.get(source.scheme)
        return source.hostname is not None and (source.hostname, source.port or default) == (
            target.hostname,
            target.port or default,
        )
    except ValueError:  # malformed port or IPv6 literal
        return False


def external_origin(conn: HTTPConnection, general: GeneralSettings) -> str:
    """``scheme://host[:port]`` as the browser reaches Parlarr, for URLs pasted into other apps
    (webhook URLs, the Bazarr command). Behind a trusted proxy: ``X-Forwarded-Proto``, the
    effective host (else ``Host``) and the last ``X-Forwarded-Port``, which is added when the
    host has no port and it is not the scheme's default. Proxy headers of other peers are
    ignored, as everywhere."""
    scheme = "https" if is_https(conn, general) else "http"
    host = effective_host(conn, general) or conn.url.netloc
    port = ",".join(conn.headers.getlist("x-forwarded-port")).split(",")[-1].strip()
    has_port = "]:" in host if host.startswith("[") else ":" in host
    valid = port.isascii() and port.isdigit() and len(port) <= 5
    default = "443" if scheme == "https" else "80"
    if valid and not has_port and port != default and _trusted(_peer(conn), general):
        host = f"{host}:{port}"
    return f"{scheme}://{host}"


# --- auth-failure rate limit (in-memory sliding window per client key) ---


def rate_key(address: str) -> str:
    """The IPv4 address, or the /64 prefix of an IPv6 address (one allocation)."""
    ip = _ip(address)
    if isinstance(ip, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip) if ip is not None else address


class RateLimiter:
    """At most ``max_keys`` clients; the least recently updated one is evicted when full. Only
    the last ``RATE_LIMIT_FAILURES`` timestamps of a client matter, so each deque is bounded."""

    def __init__(self, max_keys: int = RATE_LIMIT_MAX_KEYS) -> None:
        self.max_keys = max_keys
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._failures)

    def check(self, ip: str) -> None:
        """Raise ``RateLimited`` once the client has used up its failures in the window."""
        key = rate_key(ip)
        failures = self._failures.get(key)
        if failures is None:
            return
        cutoff = monotonic() - RATE_LIMIT_WINDOW_S
        while failures and failures[0] <= cutoff:
            failures.popleft()
        if not failures:
            del self._failures[key]  # keep the table small
        elif len(failures) >= RATE_LIMIT_FAILURES:
            raise RateLimited("Too many failed authentication attempts; try again later")

    def fail(self, ip: str) -> float:
        """Record a failure; returns its timestamp so ``release`` can withdraw it."""
        key = rate_key(ip)
        failures = self._failures.setdefault(key, deque(maxlen=RATE_LIMIT_FAILURES))
        stamp = monotonic()
        failures.append(stamp)
        self._failures.move_to_end(key)
        while len(self._failures) > self.max_keys:
            self._failures.popitem(last=False)
        return stamp

    def release(self, ip: str, stamp: float) -> None:
        """Withdraw a failure recorded up front for an attempt that then succeeded."""
        failures = self._failures.get(rate_key(ip))
        if failures is not None and stamp in failures:
            failures.remove(stamp)


def check_api_key(state: AuthState, limiter: RateLimiter, ip: str, key: str | None) -> None:
    """Valid key → accepted and never rate limited (a shared address must not lock out
    webhooks); missing key → 401; wrong key → 429 while the client is blocked, otherwise a
    counted failure and 401."""
    if not key:
        raise Unauthorized("API key required (X-Api-Key header or apikey query parameter)")
    if hmac.compare_digest(key.encode(), state.api_key.encode()):
        return
    limiter.check(ip)
    limiter.fail(ip)
    raise Unauthorized("Invalid API key")


def parse_basic(header: str | None) -> tuple[str, str] | None:
    if not header or not header.lower().startswith("basic "):
        return None
    try:
        username, sep, password = base64.b64decode(header[6:].strip()).decode().partition(":")
    except ValueError:  # includes binascii.Error and UnicodeDecodeError
        return None
    return (username, password) if sep else None


async def check_credentials(
    state: AuthState, limiter: RateLimiter, ip: str, username: str, password: str
) -> bool:
    """Username + password check with rate limiting (raises ``RateLimited`` when blocked).

    The attempt counts as a failure before scrypt is awaited and is withdrawn on success, so
    attempts in flight at the same time cannot get past the limit."""
    limiter.check(ip)
    stamp = limiter.fail(ip)
    user = state.user
    ok = user is not None and hmac.compare_digest(username.encode(), user.username.encode())
    # Always run scrypt so a wrong username takes as long as a wrong password.
    stored = user.password_hash if user else _DUMMY_HASH
    loop = asyncio.get_running_loop()
    ok = await loop.run_in_executor(_SCRYPT_POOL, verify_password, password, stored) and ok
    if ok:
        limiter.release(ip, stamp)
    return ok

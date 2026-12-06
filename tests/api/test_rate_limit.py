"""10 failed auth attempts in 5 minutes from one IPv4 address or IPv6 /64 → 429 with
Retry-After; a valid API key is never refused (acceptance 5, SEC-07)."""

import asyncio
import base64
import time

import pytest
from fastapi import FastAPI

from parlarr.api import auth
from parlarr.core.errors import RateLimited
from tests.plugins.app import PASSWORD, REMOTE_CLIENT, SetupDone, make_client

pytestmark = pytest.mark.anyio

WRONG = {"X-Api-Key": "f" * 32}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(auth, "monotonic", clock)
    return clock


async def test_eleventh_failure_is_rate_limited(
    app: FastAPI, setup_done: SetupDone, clock: Clock
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        for _ in range(10):
            assert (await client.get("/api/v1/system/status", headers=WRONG)).status_code == 401
        blocked = await client.get("/api/v1/system/status", headers=WRONG)
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == "300"
        assert blocked.json()["code"] == "rate_limited"
        # The valid key from the blocked address still works: a shared address (NAT, Docker
        # gateway, proxy) must not lock out Sonarr, Radarr or Bazarr webhooks.
        good = {"X-Api-Key": setup_done.api_key}
        assert (await client.get("/api/v1/system/status", headers=good)).status_code == 200
        assert (
            await client.get("/api/v1/system/status", params={"apikey": setup_done.api_key})
        ).status_code == 200
        # Missing keys are not attempts: still a plain 401.
        assert (await client.get("/api/v1/system/status")).status_code == 401
        clock.now += 301  # the window slides past every failure
        assert (await client.get("/api/v1/system/status", headers=WRONG)).status_code == 401
    async with make_client(app, ("198.51.100.1", 1)) as other:
        good = {"X-Api-Key": setup_done.api_key}
        assert (await other.get("/api/v1/system/status", headers=good)).status_code == 200


async def test_success_does_not_reset_the_window(
    app: FastAPI, setup_done: SetupDone, clock: Clock
) -> None:
    good = {"X-Api-Key": setup_done.api_key}
    async with make_client(app, REMOTE_CLIENT) as client:
        for _ in range(9):
            await client.get("/api/v1/system/status", headers=WRONG)
        assert (await client.get("/api/v1/system/status", headers=good)).status_code == 200
        assert (await client.get("/api/v1/system/status", headers=WRONG)).status_code == 401
        assert (await client.get("/api/v1/system/status", headers=WRONG)).status_code == 429
        # Password attempts from the blocked address are locked out, even the right one.
        login = await client.post("/login", data={"username": "admin", "password": PASSWORD})
        assert login.headers["location"] == "/login?error=rate_limited"


async def test_login_and_basic_failures_count(
    app: FastAPI, setup_done: SetupDone, clock: Clock
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        for _ in range(5):
            response = await client.post("/login", data={"username": "admin", "password": "x"})
            assert response.status_code == 303
        await client.put(
            "/api/v1/settings/general",
            json={"authMethod": "basic"},
            headers={"X-Api-Key": setup_done.api_key},
        )
        bad = base64.b64encode(b"admin:wrong").decode()
        for _ in range(5):
            response = await client.get(
                "/initialize.json", headers={"Authorization": f"Basic {bad}"}
            )
            assert response.status_code == 401
        good = base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
        response = await client.get("/initialize.json", headers={"Authorization": f"Basic {good}"})
        assert response.status_code == 429
        # A native form post gets a redirect the login page can show, not a JSON body.
        login = await client.post("/login", data={"username": "admin", "password": PASSWORD})
        assert login.status_code == 303
        assert login.headers["location"] == "/login?error=rate_limited"


async def test_forwarded_client_is_limited_not_the_proxy(
    app: FastAPI, setup_done: SetupDone, clock: Clock
) -> None:
    good = {"X-Api-Key": setup_done.api_key}
    async with make_client(app, api_key=setup_done.api_key) as api:
        await api.put("/api/v1/settings/general", json={"trustedProxies": ["10.0.0.2"]})
    async with make_client(app, ("10.0.0.2", 1)) as proxy:
        attacker = {**WRONG, "X-Forwarded-For": "203.0.113.50"}
        for _ in range(11):
            await proxy.get("/api/v1/system/status", headers=attacker)
        assert (await proxy.get("/api/v1/system/status", headers=attacker)).status_code == 429
        allowed = await proxy.get(
            "/api/v1/system/status", headers={**good, "X-Forwarded-For": "203.0.113.50"}
        )
        assert allowed.status_code == 200
        neighbour = await proxy.get(
            "/api/v1/system/status", headers={**WRONG, "X-Forwarded-For": "203.0.113.51"}
        )
        assert neighbour.status_code == 401


async def test_ipv6_clients_are_limited_per_64(
    app: FastAPI, setup_done: SetupDone, clock: Clock
) -> None:
    """Rotating addresses inside one IPv6 allocation does not escape the limit."""
    for i in range(10):
        async with make_client(app, (f"2001:db8:1:2::{i + 1:x}", 1)) as client:
            assert (await client.get("/api/v1/system/status", headers=WRONG)).status_code == 401
    async with make_client(app, ("2001:db8:1:2:ffff::1", 1)) as same_64:
        assert (await same_64.get("/api/v1/system/status", headers=WRONG)).status_code == 429
    async with make_client(app, ("2001:db8:1:3::1", 1)) as other_64:
        assert (await other_64.get("/api/v1/system/status", headers=WRONG)).status_code == 401


async def test_ipv4_mapped_clients_count_as_ipv4(
    app: FastAPI, setup_done: SetupDone, clock: Clock
) -> None:
    """``::ffff:a.b.c.d`` is its IPv4 address: mapped clients share no /64 window."""
    async with make_client(app, ("::ffff:192.0.2.1", 1)) as first:
        for _ in range(10):
            await first.get("/api/v1/system/status", headers=WRONG)
        assert (await first.get("/api/v1/system/status", headers=WRONG)).status_code == 429
    async with make_client(app, ("192.0.2.1", 1)) as same:
        assert (await same.get("/api/v1/system/status", headers=WRONG)).status_code == 429
    async with make_client(app, ("::ffff:192.0.2.2", 1)) as second:
        assert (await second.get("/api/v1/system/status", headers=WRONG)).status_code == 401


def test_rate_key() -> None:
    assert auth.rate_key("203.0.113.7") == "203.0.113.7"
    assert auth.rate_key("::ffff:203.0.113.7") == "203.0.113.7"
    assert auth.rate_key("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"
    assert auth.rate_key("fe80::1%eth0") == "fe80::/64"
    assert auth.rate_key("testclient") == "testclient"


def test_table_is_capped_at_10000_keys(clock: Clock) -> None:
    limiter = auth.RateLimiter()
    for _ in range(auth.RATE_LIMIT_FAILURES):
        limiter.fail("198.51.100.1")
    with pytest.raises(RateLimited):
        limiter.check("198.51.100.1")
    for i in range(10_000):
        clock.now += 0.001
        limiter.fail(f"10.{i >> 16 & 255}.{i >> 8 & 255}.{i & 255}")
    assert len(limiter) == 10_000
    limiter.check("198.51.100.1")  # least recently updated: evicted, so no longer blocked
    limiter.check("10.0.39.15")  # the newest client is still tracked but not blocked


async def test_concurrent_password_attempts_cannot_pass_the_limit(
    app: FastAPI, setup_done: SetupDone, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks = 0
    real_verify = auth.verify_password

    def counting_verify(password: str, stored: str) -> bool:
        nonlocal checks
        checks += 1
        time.sleep(0.02)  # keep every attempt in flight while the others arrive
        return real_verify(password, stored)

    monkeypatch.setattr(auth, "verify_password", counting_verify)
    async with make_client(app, REMOTE_CLIENT) as client:
        logins = await asyncio.gather(
            *(client.post("/login", data={"username": "admin", "password": "x"}) for _ in range(15))
        )
        assert checks == 10
        locations = [r.headers["location"] for r in logins]
        assert locations.count("/login?error=rate_limited") == 5
        clock.now += 301
        await client.put(
            "/api/v1/settings/general",
            json={"authMethod": "basic"},
            headers={"X-Api-Key": setup_done.api_key},
        )
        bad = {"Authorization": "Basic " + base64.b64encode(b"admin:wrong").decode()}
        basics = await asyncio.gather(
            *(client.get("/initialize.json", headers=bad) for _ in range(15))
        )
        assert checks == 20
        assert sorted(r.status_code for r in basics) == [401] * 10 + [429] * 5

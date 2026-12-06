"""UI sessions (forms and Basic), local-address bypass, trusted proxies, API key handling."""

import base64
import re
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api import auth, deps, testers
from parlarr.core.errors import RateLimited
from tests.plugins.app import PASSWORD, REMOTE_CLIENT, SetupDone, make_client

pytestmark = pytest.mark.anyio


async def put_general(app: FastAPI, key: str, **values: object) -> None:
    async with make_client(app, api_key=key) as client:
        response = await client.put("/api/v1/settings/general", json=values)
        assert response.status_code == 200, response.text


async def login(client: httpx2.AsyncClient, **form: str) -> httpx2.Response:
    data = {"username": "admin", "password": PASSWORD, **form}
    return await client.post("/login", data=data)


def cookie_attributes(response: httpx2.Response) -> str:
    header = response.headers["set-cookie"]
    assert header.startswith(f"{auth.SESSION_COOKIE}=")
    return header.lower()


async def test_api_key_header_and_query(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as client:
        assert (await client.get("/api/v1/system/status")).status_code == 401
        header = {"X-Api-Key": setup_done.api_key}
        assert (await client.get("/api/v1/system/status", headers=header)).status_code == 200
        query = {"apikey": setup_done.api_key}
        assert (await client.get("/api/v1/system/status", params=query)).status_code == 200
    assert re.fullmatch(r"[0-9a-f]{32}", setup_done.api_key)


async def test_forms_login_cookie_and_initialize(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        assert (await client.get("/initialize.json")).status_code == 401
        response = await login(client, returnUrl="/movies?sort=title")
        assert response.status_code == 303
        assert response.headers["location"] == "/movies?sort=title"
        attributes = cookie_attributes(response)
        assert "httponly" in attributes
        assert "samesite=strict" in attributes
        assert "path=/" in attributes
        assert "secure" not in attributes  # plain HTTP
        assert "max-age" not in attributes  # no "remember me": browser session cookie
        init = await client.get("/initialize.json")
        assert init.status_code == 200
        assert init.headers["cache-control"] == "no-store"
        assert init.json()["apiKey"] == setup_done.api_key
        assert init.json()["authMethod"] == "forms"
        # Acceptance 3: the cookie alone never reaches the API.
        assert (await client.get("/api/v1/system/status")).status_code == 401


async def test_remember_me_sets_max_age(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await login(client, rememberMe="on")
        assert f"max-age={30 * 86400}" in cookie_attributes(response)


async def test_wrong_password_redirects_with_error(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await login(client, password="wrong password", returnUrl="/activity")
        assert response.status_code == 303
        assert response.headers["location"] == "/login?error=1&returnUrl=%2Factivity"
        assert "set-cookie" not in response.headers
        wrong_user = await login(client, username="root")
        assert wrong_user.headers["location"] == "/login?error=1"


async def test_cross_site_login_is_refused(app: FastAPI, setup_done: SetupDone) -> None:
    """Acceptance 13: a cross-site form post cannot log a browser in (login CSRF)."""
    async with make_client(app, REMOTE_CLIENT) as client:
        for headers in (
            {"Origin": "https://evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Origin": "http://localhost.evil.example"},
        ):
            response = await client.post(
                "/login", data={"username": "admin", "password": PASSWORD}, headers=headers
            )
            assert (response.status_code, response.json()["code"]) == (403, "forbidden")
            assert "set-cookie" not in response.headers
        same = await client.post(
            "/login",
            data={"username": "admin", "password": PASSWORD},
            headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
        )
        assert same.status_code == 303
        assert auth.SESSION_COOKIE in same.headers["set-cookie"]


@pytest.mark.parametrize(
    "target", ["https://evil.example/", "//evil.example/x", "/\\evil", "javascript:alert(1)", ""]
)
async def test_return_url_must_be_same_origin(
    app: FastAPI, setup_done: SetupDone, target: str
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await login(client, returnUrl=target)
        assert response.headers["location"] == "/"


async def test_login_before_setup_goes_to_setup(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await login(client)
        assert (response.status_code, response.headers["location"]) == (303, "/setup")


async def test_logout_clears_the_cookie(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        await login(client)
        response = await client.get("/logout")
        assert (response.status_code, response.headers["location"]) == (303, "/login")
        assert 'parlarr_session=""' in response.headers["set-cookie"]
        assert (await client.get("/initialize.json")).status_code == 401
        again = await client.get("/logout")  # no session: just the redirect
        assert again.status_code == 303
        assert "set-cookie" not in again.headers


async def test_tampered_and_expired_sessions_are_rejected(
    app: FastAPI, setup_done: SetupDone, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        await login(client)
        cookie = client.cookies[auth.SESSION_COOKIE]
        user_id, epoch, expires, signature = cookie.split(".")
        for forged in (
            f"{user_id}.{epoch}.{int(expires) + 999}.{signature}",
            f"{user_id}.{int(epoch) + 1}.{expires}.{signature}",
            f"{user_id}.{epoch}.{expires}.extra.{signature}",
            "garbage",
            f"{user_id}.{epoch}.{expires}.\xe9",  # non-ASCII (cookies decode as latin-1)
        ):
            client.cookies.clear()
            # Raw header bytes: the client's cookie jar refuses non-ASCII values.
            raw = {"cookie": f"{auth.SESSION_COOKIE}={forged}".encode("latin-1")}
            assert (await client.get("/initialize.json", headers=raw)).status_code == 401, forged
        client.cookies.clear()
        client.cookies.set(auth.SESSION_COOKIE, cookie)
        assert (await client.get("/initialize.json")).status_code == 200
        monkeypatch.setattr(auth, "now", lambda: int(expires) + 1)
        assert (await client.get("/initialize.json")).status_code == 401


async def test_non_ascii_cookie_on_a_page_is_not_a_server_error(
    app: FastAPI, setup_done: SetupDone
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        raw = {"cookie": f"{auth.SESSION_COOKIE}=1.0.9999999999.\xe9".encode("latin-1")}
        response = await client.get("/movies", headers=raw)
        assert response.status_code == 303
        assert response.headers["location"].startswith("/login")


async def test_reset_keeps_the_user_when_the_secret_cannot_be_rotated(
    app: FastAPI, setup_done: SetupDone, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(auth, "_put_app_state", broken)
    with pytest.raises(RuntimeError):
        await auth.delete_users()
    assert (await auth.load_state()).user is not None


async def test_secure_cookie_behind_trusted_https_proxy(
    app: FastAPI, setup_done: SetupDone
) -> None:
    await put_general(app, setup_done.api_key, trustedProxies=["203.0.113.0/24"])
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await client.post(
            "/login",
            data={"username": "admin", "password": PASSWORD},
            headers={"X-Forwarded-Proto": "https"},
        )
        assert "secure" in cookie_attributes(response)


async def test_untrusted_forwarded_proto_does_not_set_secure(
    app: FastAPI, setup_done: SetupDone
) -> None:
    async with make_client(app, REMOTE_CLIENT) as client:
        response = await client.post(
            "/login",
            data={"username": "admin", "password": PASSWORD},
            headers={"X-Forwarded-Proto": "https"},
        )
        assert "secure" not in cookie_attributes(response)


async def test_local_bypass_skips_ui_session_only(app: FastAPI, setup_done: SetupDone) -> None:
    await put_general(app, setup_done.api_key, authenticationRequired="disabledForLocalAddresses")
    async with make_client(app, ("192.168.1.20", 40000)) as lan:
        init = await lan.get("/initialize.json")
        assert init.status_code == 200
        assert init.json()["apiKey"] == setup_done.api_key
        assert (await lan.get("/api/v1/system/status")).status_code == 401  # key still required
    for address in (
        "10.1.2.3",
        "172.20.0.5",
        "127.0.0.1",
        "169.254.1.1",
        "fd00::5",
        "fe80::1",
        "::ffff:192.168.1.5",
    ):
        async with make_client(app, (address, 1)) as client:
            assert (await client.get("/initialize.json")).status_code == 200, address
    for address in ("203.0.113.7", "8.8.8.8", "100.64.0.1", "2001:db8::1", "::ffff:8.8.8.8"):
        async with make_client(app, (address, 1)) as client:
            assert (await client.get("/initialize.json")).status_code == 401, address


async def test_local_bypass_needs_an_allowed_host(app: FastAPI, setup_done: SetupDone) -> None:
    """DNS rebinding: a LAN client reaching Parlarr through a foreign name gets no bypass."""
    await put_general(app, setup_done.api_key, authenticationRequired="disabledForLocalAddresses")
    async with make_client(app, ("192.168.1.5", 1)) as lan:
        for host in ("192.168.1.10:9797", "LOCALHOST", "localhost.", "[fd00::1]:9797"):
            response = await lan.get("/initialize.json", headers={"Host": host})
            assert response.status_code == 200, host
        for host in ("evil.example", "evil.example:9797", "localhost.evil.example", "", "::1"):
            response = await lan.get("/initialize.json", headers={"Host": host})
            assert response.status_code == 401, host
        await put_general(
            app,
            setup_done.api_key,
            authenticationRequired="disabledForLocalAddresses",
            allowedHosts=["NAS.home.arpa"],
        )
        response = await lan.get("/initialize.json", headers={"Host": "nas.home.arpa:9797"})
        assert response.status_code == 200
        assert (
            await lan.get("/initialize.json", headers={"Host": "evil.example"})
        ).status_code == 401


async def test_forwarded_for_only_from_trusted_proxy(
    app: FastAPI, setup_done: SetupDone, caplog: pytest.LogCaptureFixture
) -> None:
    await put_general(app, setup_done.api_key, authenticationRequired="disabledForLocalAddresses")
    async with make_client(app, REMOTE_CLIENT) as client:
        # An untrusted peer cannot claim to be local.
        for forged in ("127.0.0.1", "192.168.1.50"):
            response = await client.get("/initialize.json", headers={"X-Forwarded-For": forged})
            assert response.status_code == 401, forged
    assert [h.message for h in await testers.HEALTH_SOURCES["auth"]()] == [
        "proxy headers from untrusted peer 203.0.113.7; add it to trusted proxies"
    ]
    async with make_client(app, ("172.18.0.2", 1)) as proxy:
        assert (await proxy.get("/initialize.json")).status_code == 200  # local, no proxy header
        public = {"X-Forwarded-For": "203.0.113.9"}
        # A proxy header from an untrusted (local) peer: something forwards for it, so the
        # request is non-local, a warning is logged once and the health check reports it.
        caplog.clear()
        for headers in (public, {"Forwarded": "for=192.168.1.9"}, {"X-Real-IP": "10.0.0.9"}):
            assert (await proxy.get("/initialize.json", headers=headers)).status_code == 401
        warnings = [r for r in caplog.records if "untrusted peer 172.18.0.2" in r.getMessage()]
        assert len(warnings) == 1
        health = await testers.HEALTH_SOURCES["auth"]()
        assert [(h.source, h.type) for h in health] == [("auth", "warning")] * 2
        assert "untrusted peer 172.18.0.2; add it to trusted proxies" in health[0].message
        assert {"172.18.0.2", "203.0.113.7"} == deps.UNTRUSTED_PROXY_PEERS
        await put_general(
            app,
            setup_done.api_key,
            authenticationRequired="disabledForLocalAddresses",
            trustedProxies=["172.18.0.0/16"],
        )
        # Trusted proxy: the forwarded public client counts.
        assert (await proxy.get("/initialize.json", headers=public)).status_code == 401
        chain = {"X-Forwarded-For": "203.0.113.9, 192.168.1.50", "X-Forwarded-Host": "10.0.0.5"}
        # Rightmost untrusted hop wins: the LAN address.
        assert (await proxy.get("/initialize.json", headers=chain)).status_code == 200
        # Addresses left of it come from the client: a forged LAN address does not count.
        forged = {"X-Forwarded-For": "192.168.1.5, 203.0.113.9", "X-Forwarded-Host": "10.0.0.5"}
        assert (await proxy.get("/initialize.json", headers=forged)).status_code == 401
        # Every hop trusted: the leftmost address is the client.
        hops = {"X-Forwarded-For": "172.18.0.9, 172.18.0.3", "X-Forwarded-Host": "10.0.0.5"}
        assert (await proxy.get("/initialize.json", headers=hops)).status_code == 200


async def test_unknown_client_behind_a_trusted_proxy(app: FastAPI, setup_done: SetupDone) -> None:
    """Acceptance 4: a trusted proxy without a usable X-Forwarded-For leaves the client unknown,
    which is never local (not the proxy's private address) and is rate limited by the proxy."""
    await put_general(
        app,
        setup_done.api_key,
        authenticationRequired="disabledForLocalAddresses",
        trustedProxies=["10.0.0.2"],
    )
    allowed_host = {"X-Forwarded-Host": "192.168.1.10"}
    async with make_client(app, ("10.0.0.2", 1)) as proxy:
        for extra in (
            {},
            {"Forwarded": "for=192.168.1.5"},  # Forwarded: for= is not read
            {"X-Forwarded-For": "unknown"},
            {"X-Forwarded-For": "192.168.1.5, not-an-ip"},
        ):
            response = await proxy.get("/initialize.json", headers={**allowed_host, **extra})
            assert response.status_code == 401, extra
        local = {**allowed_host, "X-Forwarded-For": "192.168.1.5"}
        assert (await proxy.get("/initialize.json", headers=local)).status_code == 200
        for _ in range(auth.RATE_LIMIT_FAILURES):
            await proxy.post("/login", data={"username": "admin", "password": "wrong"})
    with pytest.raises(RateLimited):
        app.state.limiter.check("10.0.0.2")  # counted against the proxy's own key


async def test_effective_host_behind_a_trusted_proxy(app: FastAPI, setup_done: SetupDone) -> None:
    """SEC-15, D-A24: behind a trusted proxy the last forwarded host decides (the nearest proxy
    wrote it), the rewritten Host never does, and a missing one is never allowed."""
    await put_general(
        app,
        setup_done.api_key,
        authenticationRequired="disabledForLocalAddresses",
        trustedProxies=["10.0.0.2"],
        allowedHosts=["parlarr.lan"],
    )
    lan_client = {"Host": "10.0.0.5:9797", "X-Forwarded-For": "192.168.1.5"}
    async with make_client(app, ("10.0.0.2", 1)) as proxy:
        for extra, expected in (
            ({"X-Forwarded-Host": "evil.example"}, 401),
            ({}, 401),  # no forwarded host: no effective host, Host is ignored
            ({"X-Forwarded-Host": "192.168.1.10:9797, evil.example"}, 401),  # client's first
            ({"X-Forwarded-Host": "evil.example, 192.168.1.10:9797"}, 200),
            ({"Forwarded": "host=parlarr.lan, for=192.168.1.5;host=evil.example"}, 401),
            ({"Forwarded": "host=evil.example, for=192.168.1.5;host=parlarr.lan"}, 200),
            ({"Forwarded": 'for=192.168.1.5;host="parlarr.lan:9797";proto=http'}, 200),
            ({"Forwarded": "for=192.168.1.5;host=evil.example"}, 401),
        ):
            response = await proxy.get("/initialize.json", headers={**lan_client, **extra})
            assert response.status_code == expected, extra
        # A login through the proxy under a public name: Origin matches the forwarded host.
        login = await proxy.post(
            "/login",
            data={"username": "admin", "password": PASSWORD},
            headers={
                "Host": "parlarr:9797",
                "X-Forwarded-Host": "subs.example.com",
                "X-Forwarded-Proto": "https",
                "Origin": "https://subs.example.com",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        assert login.status_code == 303
        assert "secure" in cookie_attributes(login)
        # nginx's default rewrites Host and sends no forwarded host: Sec-Fetch-Site decides.
        rewritten = {"Host": "parlarr:9797", "Origin": "https://subs.example.com"}
        login = await proxy.post(
            "/login",
            data={"username": "admin", "password": PASSWORD},
            headers={**rewritten, "Sec-Fetch-Site": "same-origin"},
        )
        assert login.status_code == 303
        # Without Sec-Fetch-Site, an Origin and no effective host: refused.
        old_client = await proxy.post(
            "/login", data={"username": "admin", "password": PASSWORD}, headers=rewritten
        )
        assert old_client.status_code == 403
        forged = await proxy.post(
            "/login",
            data={"username": "admin", "password": PASSWORD},
            headers={"X-Forwarded-Host": "subs.example.com", "Origin": "https://evil.example"},
        )
        assert forged.status_code == 403


# Synthetic kernel routing tables (the formats of /proc/net/route and /proc/net/ipv6_route): a
# default route via 172.17.0.1 (little-endian hex), a link route, a device-only default route
# and, for IPv6, a default route via fd00::1 and a non-default one.
ROUTE_V4 = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t010011AC\t0003\t0\t0\t0\t00000000\t0\t0\t0
eth0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
wg0\t00000000\t00000000\t0001\t0\t0\t0\t00000000\t0\t0\t0
garbage line
"""
ROUTE_V6 = (
    "00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
    "fd000000000000000000000000000001 00000400 00000001 00000000 00000003 eth0\n"
    "fd000000000000000000000000000000 40 00000000000000000000000000000000 00 "
    "00000000000000000000000000000000 00000100 00000001 00000000 00000001 eth0\n"
)


@pytest.fixture
def gateways(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The container's default gateways are 172.17.0.1 and fd00::1."""
    (tmp_path / "route").write_text(ROUTE_V4)
    (tmp_path / "ipv6_route").write_text(ROUTE_V6)
    monkeypatch.setattr(
        auth, "ROUTE_FILES", (str(tmp_path / "route"), str(tmp_path / "ipv6_route"))
    )


def test_default_gateways_from_the_kernel_routing_tables(tmp_path: Path) -> None:
    (tmp_path / "route").write_text(ROUTE_V4)
    (tmp_path / "ipv6_route").write_text(ROUTE_V6)
    files = (str(tmp_path / "route"), str(tmp_path / "ipv6_route"), str(tmp_path / "missing"))
    assert {str(ip) for ip in auth.default_gateways(files)} == {"172.17.0.1", "fd00::1"}
    assert auth.default_gateways(()) == frozenset()


async def test_local_bypass_refused_for_port_forwarders(
    app: FastAPI, setup_done: SetupDone, gateways: None, caplog: pytest.LogCaptureFixture
) -> None:
    """Issue #122: behind Docker Desktop (192.168.65.0/24) and through the container's default
    gateway (docker-proxy hairpin and IPv6-to-IPv4 traffic) every client, even one from the
    internet, arrives from the forwarder's address: those peers still log in, a warning is logged
    once per address and the auth health source reports each."""
    await put_general(app, setup_done.api_key, authenticationRequired="disabledForLocalAddresses")
    forwarders = ("192.168.65.1", "192.168.65.254", "172.17.0.1", "fd00::1", "::ffff:172.17.0.1")
    for address in forwarders:
        async with make_client(app, (address, 1)) as client:
            assert (await client.get("/initialize.json")).status_code == 401, address
            assert (await client.get("/movies")).status_code == 303, address  # to the login page
    # Other LAN and bridge peers keep the bypass, next to the forwarder ranges too.
    for address in ("192.168.1.20", "192.168.64.5", "192.168.66.1", "172.17.0.2", "fd00::2"):
        async with make_client(app, (address, 1)) as client:
            assert (await client.get("/initialize.json")).status_code == 200, address
    refused = [r.getMessage() for r in caplog.records if "bypass refused" in r.getMessage()]
    assert len(refused) == 4  # once per address; ::ffff:172.17.0.1 is 172.17.0.1
    assert {"192.168.65.1", "192.168.65.254", "172.17.0.1", "fd00::1"} == auth.FORWARDER_PEERS
    health = await testers.HEALTH_SOURCES["auth"]()
    assert [(h.source, h.type) for h in health] == [("auth", "warning")] * 4
    assert health[0].message.startswith(
        "clients from 172.17.0.1 still log in: it is a port forwarder"
    )
    assert "trusted port forwarders" in health[0].message
    # The API key alone still works from a forwarder: webhooks from Sonarr and Radarr arrive.
    async with make_client(app, ("192.168.65.1", 1), api_key=setup_done.api_key) as client:
        assert (await client.get("/api/v1/system/status")).status_code == 200


async def test_trusted_forwarders_keep_the_local_bypass(
    app: FastAPI, setup_done: SetupDone, gateways: None
) -> None:
    await put_general(app, setup_done.api_key, authenticationRequired="disabledForLocalAddresses")
    async with make_client(app, ("192.168.65.1", 1)) as desktop:
        assert (await desktop.get("/initialize.json")).status_code == 401
    await put_general(
        app,
        setup_done.api_key,
        authenticationRequired="disabledForLocalAddresses",
        trustedForwarders=["192.168.65.0/24"],
    )
    async with make_client(app, ("192.168.65.1", 1)) as desktop:
        assert (await desktop.get("/initialize.json")).status_code == 200
    async with make_client(app, ("172.17.0.1", 1)) as gateway:
        assert (await gateway.get("/initialize.json")).status_code == 401  # not listed
    health = await testers.HEALTH_SOURCES["auth"]()
    assert [h.message.split(":")[0] for h in health] == ["clients from 172.17.0.1 still log in"]
    # With the bypass off there is nothing to warn about.
    await put_general(app, setup_done.api_key, authenticationRequired="enabled")
    assert await testers.HEALTH_SOURCES["auth"]() == []
    async with make_client(app, api_key=setup_done.api_key) as client:
        bad = await client.put("/api/v1/settings/general", json={"trustedForwarders": ["nope"]})
    assert bad.status_code == 422


async def test_forwarder_gateway_as_trusted_proxy_uses_the_forwarded_client(
    app: FastAPI, setup_done: SetupDone, gateways: None
) -> None:
    """A reverse proxy on the Docker host reaches the container from the gateway: listed in
    trusted proxies, its X-Forwarded-For client decides; a forwarder client is still refused."""
    await put_general(
        app,
        setup_done.api_key,
        authenticationRequired="disabledForLocalAddresses",
        trustedProxies=["172.17.0.1"],
    )
    host = {"X-Forwarded-Host": "192.168.1.10"}
    async with make_client(app, ("172.17.0.1", 1)) as proxy:
        lan = {**host, "X-Forwarded-For": "192.168.1.5"}
        assert (await proxy.get("/initialize.json", headers=lan)).status_code == 200
        desktop = {**host, "X-Forwarded-For": "192.168.65.1"}
        assert (await proxy.get("/initialize.json", headers=desktop)).status_code == 401
        assert (await proxy.get("/initialize.json", headers=host)).status_code == 401  # no XFF


async def test_login_origin_check_without_sec_fetch_site(
    app: FastAPI, setup_done: SetupDone
) -> None:
    """Acceptance 13: older clients send only Origin; it must match the effective host, and a
    missing port is the default port of the Origin's scheme."""
    await put_general(app, setup_done.api_key, trustedProxies=["10.0.0.2"])
    form = {"username": "admin", "password": PASSWORD}
    proxied = {"Host": "parlarr:9797", "Origin": "https://subs.example.com"}
    async with make_client(app, ("10.0.0.2", 1)) as proxy:
        forwarded = {**proxied, "X-Forwarded-Host": "subs.example.com"}
        assert (await proxy.post("/login", data=form, headers=forwarded)).status_code == 303
        assert (await proxy.post("/login", data=form, headers=proxied)).status_code == 403
    async with make_client(app, REMOTE_CLIENT) as direct:
        for origin, expected in (
            ("https://subs.example.com", 303),
            ("http://subs.example.com", 403),
            ("https://subs.example.com:8443", 403),
        ):
            headers = {"Host": "subs.example.com:443", "Origin": origin}
            response = await direct.post("/login", data=form, headers=headers)
            assert response.status_code == expected, origin


async def test_json_routes_refuse_text_plain(app: FastAPI, anon_client: httpx2.AsyncClient) -> None:
    """A cross-site form can send text/plain without a preflight; JSON routes must not accept
    it (FastAPI's strict content type stays on)."""
    response = await anon_client.post(
        "/api/v1/setup/credentials",
        content=b'{"username": "admin", "password": "long enough"}',
        headers={"Content-Type": "text/plain"},
    )
    assert response.status_code in (415, 422)
    assert app.state.auth.setup_required


async def test_basic_auth(app: FastAPI, setup_done: SetupDone, dist_dir: object) -> None:
    await put_general(app, setup_done.api_key, authMethod="basic")
    good = base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
    bad = base64.b64encode(b"admin:nope").decode()
    async with make_client(app, REMOTE_CLIENT) as client:
        page = await client.get("/movies")
        assert page.status_code == 401
        assert page.headers["www-authenticate"].startswith('Basic realm="Parlarr"')
        assert (
            await client.get("/movies", headers={"Authorization": f"Basic {bad}"})
        ).status_code == 401
        ok = await client.get("/movies", headers={"Authorization": f"Basic {good}"})
        assert ok.status_code == 200
        assert '<div id="root">' in ok.text
        init = await client.get("/initialize.json", headers={"Authorization": f"Basic {good}"})
        assert init.json()["authMethod"] == "basic"
        no_creds = await client.get("/initialize.json")
        assert no_creds.status_code == 401
        assert "www-authenticate" in no_creds.headers
        assert (
            await client.get("/movies", headers={"Authorization": "Basic !!"})
        ).status_code == 401


async def test_change_password_invalidates_old_sessions(
    app: FastAPI, setup_done: SetupDone
) -> None:
    async with make_client(app, REMOTE_CLIENT) as browser:
        await login(browser)
        old_cookie = browser.cookies[auth.SESSION_COOKIE]
        async with make_client(app, api_key=setup_done.api_key) as api:
            wrong = await api.put(
                "/api/v1/auth/credentials",
                json={
                    "currentPassword": "nope",
                    "username": "admin",
                    "newPassword": "new password",
                },
            )
            assert wrong.status_code == 403
            response = await api.put(
                "/api/v1/auth/credentials",
                json={
                    "currentPassword": PASSWORD,
                    "username": "demo",
                    "newPassword": "new password",
                },
            )
            assert response.status_code == 204
            assert auth.SESSION_COOKIE in response.headers["set-cookie"]
            # The browser that changed the password gets a fresh, valid cookie.
            fresh = response.cookies[auth.SESSION_COOKIE]
            assert app.state.auth.user.session_epoch == 1
        browser.cookies.clear()
        browser.cookies.set(auth.SESSION_COOKIE, fresh)
        assert (await browser.get("/initialize.json")).status_code == 200
        browser.cookies.clear()
        browser.cookies.set(auth.SESSION_COOKIE, old_cookie)
        assert (await browser.get("/initialize.json")).status_code == 401
        moved = await login(browser, username="demo", password="new password")
        assert moved.headers["location"] == "/"
        assert (await browser.get("/initialize.json")).status_code == 200
    assert app.state.auth.user.password_hash.startswith("scrypt$")


async def test_rename_without_new_password(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, REMOTE_CLIENT) as browser:
        await login(browser)
        async with make_client(app, api_key=setup_done.api_key) as api:
            response = await api.put(
                "/api/v1/auth/credentials",
                json={"currentPassword": PASSWORD, "username": "renamed"},
            )
            assert response.status_code == 204
        # No new password: the session epoch and existing sessions stay.
        assert app.state.auth.user.session_epoch == 0
        assert (await browser.get("/initialize.json")).status_code == 200
    async with make_client(app, api_key=setup_done.api_key) as api:
        short = await api.put(
            "/api/v1/auth/credentials",
            json={"currentPassword": PASSWORD, "username": "x", "newPassword": "short"},
        )
        assert short.status_code == 422
    assert app.state.auth.user.username == "renamed"


async def test_regenerate_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, api_key=setup_done.api_key) as api:
        response = await api.post("/api/v1/auth/apikey/regenerate")
        assert response.status_code == 200
        new_key = response.json()["apiKey"]
        assert re.fullmatch(r"[0-9a-f]{32}", new_key)
        assert new_key != setup_done.api_key
        assert (await api.get("/api/v1/system/status")).status_code == 401
        assert (
            await api.get("/api/v1/system/status", headers={"X-Api-Key": new_key})
        ).status_code == 200


def test_password_hash_format_and_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "SCRYPT_N", 2**15)  # the real cost
    stored = auth.hash_password("pässword")
    scheme, n, r, p, salt, digest = stored.split("$")
    assert (scheme, n, r, p) == ("scrypt", "32768", "8", "1")
    assert len(base64.b64decode(salt)) == 16
    assert len(base64.b64decode(digest)) == 64
    assert auth.verify_password("pässword", stored)
    assert not auth.verify_password("password", stored)
    assert not auth.verify_password("x", "garbage")
    assert not auth.verify_password("x", "md5$1$2$3$AA==$AA==")


def test_basic_header_parsing() -> None:
    encoded = base64.b64encode(b"user:pa:ss").decode()
    assert auth.parse_basic(f"Basic {encoded}") == ("user", "pa:ss")
    assert auth.parse_basic("Bearer x") is None
    assert auth.parse_basic(f"Basic {base64.b64encode(b'nocolon').decode()}") is None
    assert auth.parse_basic(None) is None

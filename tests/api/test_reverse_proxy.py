"""Paste-ready URLs and the URL-base redirect behind a TLS reverse proxy (issue #133).

The webhook URLs of ``GET /connections/{id}/webhook`` and the Bazarr command use the scheme, host
and port the browser used: from ``X-Forwarded-Proto``/``-Host``/``-Port`` when the peer is a
trusted proxy, never from another peer's headers. ``{urlBase}`` redirects to ``{urlBase}/`` with
a relative ``Location``.
"""

import pytest
from fastapi import FastAPI
from starlette.requests import Request

from parlarr.api import auth
from parlarr.settings.sections.general import GeneralSettings
from tests.plugins.app import REMOTE_CLIENT, SetupDone, complete_setup, make_client, running_app

pytestmark = pytest.mark.anyio

PROXY = ("10.0.0.2", 50000)
TLS = {
    "X-Forwarded-Proto": "https",
    "X-Forwarded-Host": "parlarr.example.org",
    "X-Forwarded-For": "203.0.113.9",
}


async def trust_proxy(app: FastAPI, key: str) -> None:
    base = app.state.config.url_base
    async with make_client(app, api_key=key) as client:
        body = {"trustedProxies": ["10.0.0.2"]}
        response = await client.put(f"{base}/api/v1/settings/general", json=body)
        assert response.status_code == 200, response.text


async def webhook_url(app: FastAPI, key: str, peer: tuple[str, int], **headers: str) -> str:
    """The Sonarr webhook URL (without its ``?apikey=``) as ``peer`` sending ``headers`` sees it."""
    async with make_client(app, peer, api_key=key) as client:
        created = await client.post(
            "/api/v1/connections",
            json={
                "kind": "sonarr",
                "name": "Sonarr",
                "enabled": True,
                "config": {"baseUrl": "http://sonarr.lan:8989", "apiKey": "a" * 32},
            },
        )
        assert created.status_code == 201, created.text
        path = f"/api/v1/connections/{created.json()['id']}/webhook"
        info = await client.get(path, headers=headers)
        assert info.status_code == 200, info.text
        url: str = info.json()["url"]
        return url.removesuffix(f"?apikey={key}")


async def bazarr_command(app: FastAPI, key: str, peer: tuple[str, int], **headers: str) -> str:
    base = app.state.config.url_base
    async with make_client(app, peer, api_key=key) as client:
        response = await client.get(f"{base}/api/v1/integrations/bazarr/command", headers=headers)
        assert response.status_code == 200, response.text
        command: str = response.json()["command"]
        return command


async def test_trusted_tls_proxy_gets_https_webhook_and_bazarr_urls(
    app: FastAPI, setup_done: SetupDone
) -> None:
    key = setup_done.api_key
    await trust_proxy(app, key)
    assert await webhook_url(app, key, PROXY, **TLS) == (
        "https://parlarr.example.org/api/v1/webhook/sonarr"
    )
    command = await bazarr_command(app, key, PROXY, **TLS)
    assert f'"https://parlarr.example.org/api/v1/webhook/bazarr?apikey={key}"' in command


async def test_untrusted_peer_cannot_choose_the_webhook_address(
    app: FastAPI, setup_done: SetupDone
) -> None:
    """Proxy headers from a peer outside ``trustedProxies`` are ignored: the URLs keep the
    request's own scheme and ``Host``."""
    key = setup_done.api_key
    await trust_proxy(app, key)
    headers = {**TLS, "X-Forwarded-Port": "8443"}
    url = await webhook_url(app, key, REMOTE_CLIENT, **headers)
    assert url == "http://localhost/api/v1/webhook/sonarr"
    command = await bazarr_command(app, key, REMOTE_CLIENT, **headers)
    assert '"http://localhost/api/v1/webhook/bazarr?apikey=' in command


@pytest.mark.parametrize(
    ("headers", "origin"),
    [
        # nginx `proxy_set_header Host $host` drops the port; X-Forwarded-Port restores it.
        ({"Host": "192.168.1.5", "X-Forwarded-Port": "8080"}, "http://192.168.1.5:8080"),
        ({"X-Forwarded-Host": "parlarr.example.org", "X-Forwarded-Port": "8080"},
         "http://parlarr.example.org:8080"),
        # The default port of the scheme is left out; a port in the host wins.
        ({"X-Forwarded-Proto": "https", "X-Forwarded-Host": "p.example.org",
          "X-Forwarded-Port": "443"}, "https://p.example.org"),
        ({"X-Forwarded-Host": "p.example.org:8443", "X-Forwarded-Port": "443"},
         "http://p.example.org:8443"),
        ({"X-Forwarded-Host": "[fd00::5]", "X-Forwarded-Port": "9000"}, "http://[fd00::5]:9000"),
        ({"X-Forwarded-Host": "[fd00::5]:81", "X-Forwarded-Port": "9000"}, "http://[fd00::5]:81"),
        # The nearest proxy wrote the last value; ports that are not ASCII digits are ignored.
        ({"Host": "nas.lan", "X-Forwarded-Port": "1111, 2222"}, "http://nas.lan:2222"),
        ({"Host": "nas.lan", "X-Forwarded-Port": "80a"}, "http://nas.lan"),
    ],
)  # fmt: skip
async def test_external_origin_behind_a_trusted_proxy(
    app: FastAPI, setup_done: SetupDone, headers: dict[str, str], origin: str
) -> None:
    await trust_proxy(app, setup_done.api_key)
    url = await webhook_url(app, setup_done.api_key, PROXY, **headers)
    assert url == f"{origin}/api/v1/webhook/sonarr"


def test_external_origin_of_a_direct_tls_request() -> None:
    """Without proxy headers the request's own scheme and address are used; a forwarded port
    that is not ASCII digits ("²".isdigit() is true) is ignored."""
    scope = {
        "type": "http",
        "scheme": "https",
        "server": ("parlarr.lan", 9797),
        "client": ("10.0.0.2", 50000),
        "path": "/",
        "headers": [],
    }
    general = GeneralSettings(trusted_proxies=["10.0.0.2"])
    assert auth.external_origin(Request(scope), general) == "https://parlarr.lan:9797"
    headers = [(b"host", b"nas.lan"), (b"x-forwarded-port", "8²".encode("latin-1"))]
    scope |= {"scheme": "http", "headers": headers}
    assert auth.external_origin(Request(scope), general) == "http://nas.lan"


async def test_url_base_redirect_is_relative(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """``GET /parlarr`` answers 307 to ``/parlarr/`` (query kept), not to an absolute
    ``http://`` URL built from the rewritten ``Host`` (Starlette's own slash redirect); the
    paste-ready URLs carry the URL base."""
    monkeypatch.setenv("PARLARR_URL_BASE", "/parlarr")
    async with running_app() as app, make_client(app, PROXY) as client:
        plain = await client.get("/parlarr", headers={"Host": "127.0.0.1", **TLS})
        assert (plain.status_code, plain.headers["location"]) == (307, "/parlarr/")
        query = await client.get("/parlarr?returnUrl=%2Fparlarr%2Fmovies")
        assert query.headers["location"] == "/parlarr/?returnUrl=%2Fparlarr%2Fmovies"
        key = (await complete_setup(app)).api_key
        await trust_proxy(app, key)
        command = await bazarr_command(app, key, PROXY, **TLS)
    assert '"https://parlarr.example.org/parlarr/api/v1/webhook/bazarr?apikey=' in command

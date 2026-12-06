"""Jellyfin, Emby and Plex: Test, refresh and the ``output.written`` subscriber (02-contracts.md
sections 11.4 and 11.6)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any, cast

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core import events
from parlarr.integrations import mediaservers, subscribers
from parlarr.integrations.connections import KINDS, store
from parlarr.integrations.mediaservers import (
    IntegrationError,
    MediaServerClient,
    PlexClient,
    PlexConfig,
)
from tests.mocks.mediaservers import MediaServerMock
from tests.plugins.app import SetupDone, make_client
from tests.plugins.integrations import MEDIA_TOKEN
from tests.plugins.jobs import wait_until

pytestmark = pytest.mark.anyio

FLAVORS = ("jellyfin", "emby", "plex")


def config(kind: str, url: str, token: str = MEDIA_TOKEN, **extra: Any) -> dict[str, Any]:
    secret = "token" if kind == "plex" else "apiKey"
    return {"baseUrl": url, secret: token, **extra}


@pytest.fixture
def servers(
    jellyfin_mock: MediaServerMock,
    jellyfin_url: str,
    emby_mock: MediaServerMock,
    emby_url: str,
    plex_mock: MediaServerMock,
    plex_url: str,
) -> dict[str, tuple[MediaServerMock, str]]:
    return {
        "jellyfin": (jellyfin_mock, jellyfin_url),
        "emby": (emby_mock, emby_url),
        "plex": (plex_mock, plex_url),
    }


@pytest.mark.parametrize("kind", FLAVORS)
async def test_check_ok_wrong_token_and_wrong_server(
    kind: str, servers: dict[str, tuple[MediaServerMock, str]]
) -> None:
    mock, url = servers[kind]
    info = KINDS[kind]
    good = info.factory(info.model.model_validate(config(kind, url)))
    bad = info.factory(info.model.model_validate(config(kind, url, "wrong-token-000")))
    try:
        result = await good.check()
        assert result.ok, result.message
        assert result.message.startswith(
            {"plex": "Plex 1.41", "emby": "Emby 10"}.get(kind, "Jellyfin 10")
        )
        failed = await bad.check()
        assert not failed.ok and "rejected the credentials" in failed.message
        mock.fail("GET /*", status=200, body={"hello": "world"})
        assert not (await good.check()).ok
    finally:
        await good.aclose()
        await bad.aclose()
    assert "wrong-token-000" not in failed.message


async def test_refresh_bodies_and_plex_section_choice(
    servers: dict[str, tuple[MediaServerMock, str]],
) -> None:
    for kind in ("jellyfin", "emby"):
        mock, url = servers[kind]
        client = KINDS[kind].factory(KINDS[kind].model.model_validate(config(kind, url)))
        try:
            await cast(MediaServerClient, client).refresh_path("/data/tv/Show/S01E01.mkv")
        finally:
            await client.aclose()
        (call,) = mock.calls_to("POST", "/Library/Media/Updated")
        assert call.json() == {
            "Updates": [{"Path": "/data/tv/Show/S01E01.mkv", "UpdateType": "Modified"}]
        }
    plex_mock, plex_url = servers["plex"]
    plex = PlexClient(PlexConfig.model_validate(config("plex", plex_url)))
    try:
        await plex.refresh_path("/data/tv/Invented Show/Season 01/E01.mkv")
        with pytest.raises(IntegrationError, match="no library section"):
            await plex.refresh_path("/elsewhere/E01.mkv")
    finally:
        await plex.aclose()
    (refresh,) = plex_mock.calls_to("GET", "/library/sections/*/refresh")
    assert refresh.path == "/library/sections/2/refresh"
    assert refresh.query["path"] == ["/data/tv/Invented Show/Season 01"]
    assert plex_mock.calls_to("GET", "/library/sections")[0].headers["accept"] == "application/json"


@pytest.fixture
async def running(job_db: None) -> AsyncIterator[None]:
    await subscribers.start()
    try:
        yield
    finally:
        await wait_until(_idle)
        await subscribers.stop()


async def _idle() -> bool:
    return not events.bus._tasks


def written(path: str) -> None:
    events.bus.publish(
        events.EventType.OUTPUT_WRITTEN,
        events.OutputWritten(
            job_id=1, video_path=path, language="fr", files=[], title_kind=None, title_id=None
        ),
    )


async def test_output_written_refreshes_each_enabled_server_once_with_the_mapped_path(
    running: None, servers: dict[str, tuple[MediaServerMock, str]], caplog: pytest.LogCaptureFixture
) -> None:
    """Acceptance 3."""
    mappings = [{"local": "/media", "remote": "/data"}]
    for kind, (_, url) in servers.items():
        await store.create(kind, kind.title(), True, config(kind, url, pathMappings=mappings))
    jelly_url = servers["jellyfin"][1]
    await store.create("jellyfin", "Disabled", False, config("jellyfin", jelly_url))
    caplog.set_level(logging.INFO, logger="parlarr.integrations.subscribers")
    written("/media/tv/Invented Show/Season 01/E01.mkv")
    await wait_until(_idle)
    for kind, (mock, _) in servers.items():
        expected = "/data/tv/Invented Show/Season 01"
        if kind != "plex":
            expected += "/E01.mkv"
        assert mock.refreshed == [expected], kind
    assert "/media/tv" not in caplog.text  # logs name the file only


async def test_a_failing_server_does_not_stop_the_others(
    running: None, servers: dict[str, tuple[MediaServerMock, str]], caplog: pytest.LogCaptureFixture
) -> None:
    jelly, jelly_url = servers["jellyfin"]
    emby, emby_url = servers["emby"]
    await store.create("jellyfin", "Jellyfin", True, config("jellyfin", jelly_url))
    await store.create("emby", "Emby", True, config("emby", emby_url, MEDIA_TOKEN))
    jelly.fail("POST /Library/Media/Updated", status=500, body={"error": MEDIA_TOKEN})
    written("/data/movies/Film.mkv")
    await wait_until(_idle)
    assert emby.refreshed == ["/data/movies/Film.mkv"]
    assert "refresh of Film.mkv on connection" in caplog.text
    assert MEDIA_TOKEN not in caplog.text  # the echoed token is redacted


@pytest.mark.parametrize("kind", FLAVORS)
async def test_connection_test_endpoint(
    kind: str,
    app: FastAPI,
    setup_done: SetupDone,
    servers: dict[str, tuple[MediaServerMock, str]],
) -> None:
    """Acceptance 5 over HTTP: unsaved values, a saved connection and a wrong token."""
    _, url = servers[kind]
    async with make_client(app, api_key=setup_done.api_key) as http:
        ok = await http.post(
            "/api/v1/connections/test", json={"kind": kind, "config": config(kind, url)}
        )
        assert ok.status_code == 200 and ok.json()["ok"] is True
        body = {
            "kind": kind,
            "name": kind,
            "enabled": True,
            "config": config(kind, url, "bad-token-0000"),
        }
        created = (await http.post("/api/v1/connections", json=body)).json()
        assert created["category"] == "media_server"
        failed = await http.post(f"/api/v1/connections/{created['id']}/test")
        assert failed.json()["ok"] is False and "bad-token-0000" not in failed.text
        # A different host without the secret answers 422 and sends nothing (SEC-43).
        moved = {"id": created["id"], "kind": kind, "config": {"baseUrl": "http://127.0.0.2:1"}}
        assert (await http.post("/api/v1/connections/test", json=moved)).status_code == 422


@pytest.mark.parametrize(
    ("headers", "body", "low", "high"),
    [
        ({"retry-after": "2"}, b"", 2.0, 2.1),
        ({"retry-after": "nan"}, b"", 1.0, 1.1),  # issue #111: invalid, so the backoff
        ({"retry-after": "inf"}, b"", 1.0, 1.1),
        ({"retry-after": "-5"}, b"", 1.0, 1.1),
        ({}, b'{"retry_after": NaN}', 1.0, 1.1),  # Python's JSON parser accepts NaN
        ({}, b'{"retry_after": Infinity}', 1.0, 1.1),
        ({}, b'{"retry_after": -1}', 1.0, 1.1),
        ({}, b'{"retry_after": "soon"}', 1.0, 1.1),
        ({}, b'{"retry_after": 0.5}', 0.5, 0.6),
        ({"retry-after": "9999"}, b"", mediaservers.MAX_WAIT_S, mediaservers.MAX_WAIT_S),
    ],
)
def test_retry_after_is_finite_and_bounded(
    headers: dict[str, str], body: bytes, low: float, high: float
) -> None:
    delay = mediaservers._retry_after(httpx2.Response(429, headers=headers, content=body), 0)
    assert low <= delay <= high

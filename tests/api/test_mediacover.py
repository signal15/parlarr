"""Poster/fanart proxy and cache (02-contracts.md section 13.1; SEC-27, SEC-47)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.library import Movie, Series
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.library.sync import LibrarySync
from tests.mocks import arr
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> AsyncIterator[httpx2.AsyncClient]:
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    await LibrarySync().sync(None, full=False)
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def title_id(model: type[Movie] | type[Series], arr_id: int) -> int:
    async with session_scope() as session:
        found = await session.scalar(sa.select(model.id).where(model.arr_id == arr_id))
    assert found is not None
    return found


async def test_cover_is_proxied_and_cached(
    app: FastAPI, client: httpx2.AsyncClient, radarr_mock: arr.ArrMock
) -> None:
    movie = await title_id(Movie, 1)
    url = f"/api/v1/mediacover/movie/{movie}/poster"
    first = await client.get(url)
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/png" and first.content.startswith(b"\x89PNG")
    assert first.headers["cache-control"] == "private, max-age=86400"
    second = await client.get(url)
    assert second.content == first.content
    assert len(radarr_mock.calls_to("GET", "/MediaCover/*")) == 1  # the second came from cache
    folder = app.state.config.cache_dir / "mediacover"
    connection = next(folder.iterdir())
    assert sorted(p.name for p in connection.iterdir()) == [
        f"movie-{movie}-poster",
        f"movie-{movie}-poster.json",
    ]
    async with session_scope() as session:  # the app changed the image (new ?lastWrite=)
        await session.execute(
            sa.update(Movie)
            .where(Movie.id == movie)
            .values(poster_url="/MediaCover/1/poster.jpg?lastWrite=2")
        )
    await client.get(url)
    assert len(radarr_mock.calls_to("GET", "/MediaCover/*")) == 2
    fanart = await client.get(f"/api/v1/mediacover/series/{await title_id(Series, 2)}/fanart")
    assert fanart.status_code == 200 and fanart.content != first.content


async def test_cover_needs_the_key_and_accepts_the_query(
    app: FastAPI, client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    url = f"/api/v1/mediacover/movie/{await title_id(Movie, 2)}/poster"
    async with make_client(app) as anon:
        refused = await anon.get(url)
        allowed = await anon.get(url, params={"apikey": setup_done.api_key})
    assert (refused.status_code, refused.json()["code"]) == (401, "unauthorized")
    assert allowed.status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/mediacover/poster/1/poster",
        "/api/v1/mediacover/movie/1/banner",
        "/api/v1/mediacover/movie/..%2F..%2Fparlarr.db/poster",
        "/api/v1/mediacover/movie/1/..%2F..%2F..%2Fparlarr.db",
        "/api/v1/mediacover/movie/999/poster",
    ],
)
async def test_only_known_names_are_accepted(client: httpx2.AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.status_code in (404, 422), path
    assert response.headers["content-type"].startswith("application/json")
    assert b"SQLite" not in response.content


async def test_title_without_cover_and_upstream_errors(
    client: httpx2.AsyncClient, radarr_mock: arr.ArrMock
) -> None:
    movie = await title_id(Movie, 3)
    async with session_scope() as session:
        await session.execute(sa.update(Movie).where(Movie.id == movie).values(fanart_url=None))
    assert (await client.get(f"/api/v1/mediacover/movie/{movie}/fanart")).status_code == 404
    radarr_mock.fail("GET /MediaCover/*", body={"not": "an image"})
    response = await client.get(f"/api/v1/mediacover/movie/{movie}/poster")
    assert (response.status_code, response.json()["code"]) == (502, "upstream_error")


async def test_disabled_connection_serves_only_cached_covers(
    client: httpx2.AsyncClient, radarr_mock: arr.ArrMock, radarr_url: str
) -> None:
    cached = f"/api/v1/mediacover/movie/{await title_id(Movie, 1)}/poster"
    assert (await client.get(cached)).status_code == 200
    radarr = next(r for r in await store.list() if r.kind == "radarr")
    await store.update(radarr.id, name="Radarr", enabled=False, config={"baseUrl": radarr_url})
    radarr_mock.reset()

    assert (await client.get(cached)).status_code == 200  # from the cache
    other = await client.get(f"/api/v1/mediacover/movie/{await title_id(Movie, 2)}/poster")
    assert other.status_code == 404
    assert radarr_mock.calls_to("GET", "/MediaCover/*") == []  # never contacted

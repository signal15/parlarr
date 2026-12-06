"""Sonarr/Radarr API v3 clients (02-contracts.md section 11.2) against the mock servers."""

from __future__ import annotations

import gzip
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import ValidationError

from parlarr.core import http
from parlarr.integrations import arr as arr_module
from parlarr.integrations.arr import (
    MAX_SMALL_BYTES,
    ArrError,
    RadarrClient,
    RadarrConfig,
    RadarrMovie,
    SonarrClient,
    SonarrConfig,
    languages_of,
    rating_of,
    runtime_ms,
)
from tests.mocks import arr
from tests.mocks.server import serve
from tests.plugins.arr import RADARR_KEY, SONARR_KEY

pytestmark = pytest.mark.anyio


def sonarr(url: str, key: str = SONARR_KEY, **extra: Any) -> SonarrClient:
    return SonarrClient(SonarrConfig(base_url=url, api_key=key, **extra))


def radarr(url: str, key: str = RADARR_KEY) -> RadarrClient:
    return RadarrClient(RadarrConfig(base_url=url, api_key=key))


@pytest.mark.parametrize(
    ("value", "codes"),
    [
        ("eng/fre", ["en", "fr"]),
        ("English / French", ["en", "fr"]),
        ("fre / fre / Klingon", ["fr"]),
        ("Portuguese (Brazil)", ["pt"]),
        ("", []),
        (None, []),
    ],
)
def test_media_info_languages_are_normalised(value: str | None, codes: list[str]) -> None:
    assert languages_of(value) == codes


@pytest.mark.parametrize(
    ("value", "ms"),
    [("1:02:03", 3_723_000), ("45:12", 2_712_000), ("0:59", 59_000), ("", None), ("x:1", None)],
)
def test_runtime_is_parsed(value: str, ms: int | None) -> None:
    assert runtime_ms(value) == ms


def test_radarr_rating_prefers_tmdb() -> None:
    both = RadarrMovie.model_validate(
        {"id": 1, "ratings": {"imdb": {"value": 6, "votes": 9}, "tmdb": {"value": 7, "votes": 3}}}
    )
    imdb_only = RadarrMovie.model_validate({"id": 2, "ratings": {"imdb": {"value": 6, "votes": 9}}})
    assert rating_of(both).value == 7  # type: ignore[union-attr]
    assert rating_of(imdb_only).value == 6  # type: ignore[union-attr]
    assert rating_of(RadarrMovie(id=3)) is None


def test_config_needs_an_http_url() -> None:
    assert SonarrConfig(base_url=" http://sonarr:8989/ ").base_url == "http://sonarr:8989"
    for bad in ("sonarr:8989", "ftp://sonarr", "http://"):
        with pytest.raises(ValidationError):
            SonarrConfig(base_url=bad)


async def test_check_reports_app_and_version(sonarr_url: str, radarr_url: str) -> None:
    client = sonarr(sonarr_url)
    try:
        result = await client.check()
    finally:
        await client.aclose()
    assert (result.ok, result.message) == (True, "Sonarr 4.0.0.0")
    wrong_app = sonarr(radarr_url, RADARR_KEY)
    try:
        mismatch = await wrong_app.check()
    finally:
        await wrong_app.aclose()
    assert (mismatch.ok, mismatch.message) == (False, "this is Radarr, not Sonarr")


async def test_wrong_key_fails_without_echoing_it(sonarr_url: str) -> None:
    client = sonarr(sonarr_url, "f" * 32)
    try:
        result = await client.check()
        with pytest.raises(ArrError, match="rejected the API key"):
            await client.series()
    finally:
        await client.aclose()
    assert (result.ok, result.message) == (False, "Sonarr rejected the API key")
    assert "f" * 32 not in result.message


async def test_link_local_is_refused_unless_allowed(fake_dns: Callable[..., None]) -> None:
    refused = sonarr("http://169.254.169.254")
    try:
        result = await refused.check()
    finally:
        await refused.aclose()
    assert not result.ok and result.message.startswith("Sonarr: address not allowed")
    fake_dns({"metadata.test": ["169.254.169.254"]})
    allowed = sonarr("http://metadata.test", allow_link_local=True)
    try:
        attempted = await allowed.check()
    finally:
        await allowed.aclose()
    # Allowed: the address passes the policy and the (blocked-in-tests) connection is tried.
    assert not attempted.ok and "cannot reach the server" in attempted.message


async def test_resources_parse(sonarr_url: str, radarr_url: str) -> None:
    client = sonarr(sonarr_url)
    movies = radarr(radarr_url)
    try:
        series = await client.series()
        episodes = await client.episodes(1)
        files = await client.episode_files(1)
        assert await client.tags() == {1: "learn", 2: "kids"}
        assert await client.quality_profiles() == {1: "HD-1080p", 2: "Any"}
        folders = await client.root_folders()
        one = await movies.movie(1)
        listed = await movies.movies()
    finally:
        await client.aclose()
        await movies.aclose()
    assert [s.title for s in series] == ["Les Escargots de Minuit", "Tokyo Bento Club"]
    assert series[0].statistics and series[0].statistics.episode_file_count == 2
    assert [(e.season_number, e.episode_number, e.episode_file_id) for e in episodes] == [
        (1, 1, 1101),
        (1, 2, 1102),
    ]
    assert files[0].media_info and files[0].media_info.audio_languages in ("fre", "French")
    assert [f.path.rsplit("/", 1)[-1] for f in folders] == ["tv", "movies"]
    assert one.movie_file and one.movie_file.id == 101
    assert len(listed) == 5 and all(m.movie_file for m in listed)


async def test_errors_are_short_and_typed(sonarr_mock: arr.ArrMock, sonarr_url: str) -> None:
    client = sonarr(sonarr_url)
    try:
        with pytest.raises(ArrError) as missing:
            await client.series_by_id(99)
        sonarr_mock.fail("GET /api/v3/series", kind="malformed")
        with pytest.raises(ArrError, match="unexpected answer"):
            await client.series()
        sonarr_mock.fail("GET /api/v3/tag", status=500, body={"message": "x" * 5000})
        with pytest.raises(ArrError) as failed:
            await client.tags()
    finally:
        await client.aclose()
    assert missing.value.code == "not_found"
    assert len(failed.value.message) < 260 and "HTTP 500" in failed.value.message


async def test_rescan_commands(
    sonarr_mock: arr.ArrMock, sonarr_url: str, radarr_mock: arr.ArrMock, radarr_url: str
) -> None:
    client, movies = sonarr(sonarr_url), radarr(radarr_url)
    try:
        await client.rescan_series(1)
        await movies.rescan_movie(4)
    finally:
        await client.aclose()
        await movies.aclose()
    assert sonarr_mock.commands == [{"name": "RescanSeries", "seriesId": 1}]
    assert radarr_mock.commands == [{"name": "RescanMovie", "movieId": 4}]


async def test_media_cover(sonarr_url: str) -> None:
    client = sonarr(sonarr_url)
    try:
        body, content_type = await client.media_cover("/MediaCover/1/poster.jpg?lastWrite=1")
        for bad in ("http://elsewhere.test/x.jpg", "//elsewhere.test/x.jpg", "MediaCover/1"):
            with pytest.raises(ArrError, match="unexpected cover URL"):
                await client.media_cover(bad)
    finally:
        await client.aclose()
    assert body.startswith(b"\x89PNG") and content_type == "image/png"


@pytest.mark.parametrize(
    ("headers", "body", "error"),
    [
        ({"content-type": "image/svg+xml"}, b"<svg/>", "not an image"),
        ({"content-type": "text/html"}, b"<html>", "not an image"),
        ({"content-type": "image/jpeg"}, b"x" * (5 * 1024 * 1024 + 1), "larger than 5 MB"),
    ],
)
async def test_media_cover_rejects_other_types_and_large_files(
    monkeypatch: pytest.MonkeyPatch, headers: dict[str, str], body: bytes, error: str
) -> None:
    def create_client(policy: http.OutboundPolicy, **kwargs: Any) -> httpx2.AsyncClient:
        transport = httpx2.MockTransport(
            lambda request: httpx2.Response(200, headers=headers, content=body)
        )
        return httpx2.AsyncClient(transport=transport, headers=kwargs.get("headers"))

    monkeypatch.setattr(http, "create_client", create_client)
    client = sonarr("http://sonarr.test")
    try:
        with pytest.raises(ArrError, match=error):
            await client.media_cover("/MediaCover/1/poster.jpg")
    finally:
        await client.aclose()


def raw_app(body: bytes, headers: dict[str, str]) -> Any:
    """An ASGI app answering every request with ``body`` and ``headers`` (without a
    Content-Length header the body arrives chunked)."""

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        encoded = [(k.encode(), v.encode()) for k, v in headers.items()]
        await send({"type": "http.response.start", "status": 200, "headers": encoded})
        await send({"type": "http.response.body", "body": body})

    return app


STATUS = b'{"appName": "Sonarr", "version": "4.0.0.0", "padding": "'
HUGE_STATUS = STATUS + b"x" * MAX_SMALL_BYTES + b'"}'


@pytest.mark.parametrize(
    ("body", "headers", "error"),
    [
        (HUGE_STATUS, {}, "larger than"),
        (HUGE_STATUS, {"content-length": str(len(HUGE_STATUS))}, "larger than"),
        (gzip.compress(HUGE_STATUS), {"content-encoding": "gzip"}, "compressed"),
    ],
    ids=["chunked", "content-length", "gzip"],
)
async def test_check_refuses_huge_and_compressed_bodies(
    body: bytes, headers: dict[str, str], error: str
) -> None:
    """SEC-46: a status answer is read into memory only up to 1 MB, and never decompressed."""
    with serve(raw_app(body, {"content-type": "application/json", **headers})) as url:
        client = sonarr(url)
        try:
            result = await client.check()
        finally:
            await client.aclose()
    assert not result.ok
    assert "answer refused" in result.message and error in result.message


async def test_list_answers_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(arr_module, "MAX_LIST_BYTES", 1000)
    with serve(raw_app(b"[" + b"{}," * 1000 + b"{}]", {"content-type": "application/json"})) as url:
        client = sonarr(url)
        try:
            with pytest.raises(ArrError, match=r"answer refused: .* larger than 1000 bytes"):
                await client.series()
        finally:
            await client.aclose()

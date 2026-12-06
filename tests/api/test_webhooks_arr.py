"""Sonarr/Radarr webhooks over HTTP (02-contracts.md section 15.1; SEC-24, SEC-25, SEC-54)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.core import events
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.library.sync import LibrarySync
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.integrations import register_output
from tests.plugins.jobs import EventLog

pytestmark = pytest.mark.anyio

Payload = Callable[[str, str], dict[str, Any]]


@pytest.fixture
async def client(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> AsyncIterator[httpx2.AsyncClient]:
    """The app with one Sonarr and one Radarr connection and the library synced."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    await LibrarySync().sync(None, full=False)
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def file_row(kind: str, arr_file_id: int) -> MediaFile | None:
    async with session_scope() as session:
        return await session.scalar(
            sa.select(MediaFile).where(MediaFile.kind == kind, MediaFile.arr_file_id == arr_file_id)
        )


async def count(model: Any) -> int:
    async with session_scope() as session:
        return int(await session.scalar(sa.select(sa.func.count(model.id))) or 0)


def prepare(library: ArrLibrary, kind: str, event: str) -> None:
    """Change the mock library the way the app did before it sent the event."""
    match kind, event:
        case "sonarr", "Download":
            library.add_episode_file(1, 1, 3, title="Le Marché", variant="audio_only")
        case "sonarr", "Download_upgrade":
            library.add_episode_file(1, 1, 1, variant="full")
        case "sonarr", "Rename":
            library.move(1102, "Les Escargots de Minuit (2023) - S01E02 - Le Phare.mkv")
        case "sonarr", "EpisodeFileDelete":
            library.remove(1102)
        case "radarr", "Download":
            library.add_movie_file(1, file_id=201)
        case "radarr", "Download_upgrade":
            library.add_movie_file(1, file_id=301)
        case "radarr", "Rename":
            library.move(101, "Le Dernier Croissant (2022) Bluray-1080p.mkv")
        case "radarr", "MovieFileDelete":
            library.remove(101)


async def check_effect(kind: str, event: str) -> None:
    match kind, event:
        case "sonarr", "Download":
            assert await file_row("episode", 1103) is not None
        case "sonarr", "Download_upgrade":
            assert await file_row("episode", 1101) is None
            assert await file_row("episode", 11101) is not None
        case "sonarr", "Rename":
            row = await file_row("episode", 1102)
            assert row and row.path.endswith(
                "Les Escargots de Minuit (2023) - S01E02 - Le Phare.mkv"
            )
        case "sonarr", "EpisodeFileDelete":
            assert await file_row("episode", 1102) is None
        case "sonarr", "SeriesDelete":
            assert await count(Series) == 1
        case "radarr", "Download":
            assert await file_row("movie", 201) is not None
        case "radarr", "Download_upgrade":
            assert await file_row("movie", 301) is not None and await file_row("movie", 101) is None
        case "radarr", "Rename":
            row = await file_row("movie", 101)
            assert row and row.path.endswith("Le Dernier Croissant (2022) Bluray-1080p.mkv")
        case "radarr", "MovieFileDelete":
            assert await file_row("movie", 101) is None
            async with session_scope() as session:
                movie = await session.scalar(sa.select(Movie).where(Movie.arr_id == 1))
            assert movie and movie.has_file is False
        case "radarr", "MovieDelete":
            assert await count(Movie) == 4


WEBHOOK_TABLE = [
    ("sonarr", "Test", True, "test"),
    ("sonarr", "Download", True, "synced"),
    ("sonarr", "Download_upgrade", True, "synced"),
    ("sonarr", "Rename", True, "renamed"),
    ("sonarr", "EpisodeFileDelete", True, "deleted"),
    ("sonarr", "SeriesDelete", True, "deleted"),
    ("sonarr", "Grab", False, "ignored"),
    ("sonarr", "Health", False, "ignored"),
    ("radarr", "Test", True, "test"),
    ("radarr", "Download", True, "synced"),
    ("radarr", "Download_upgrade", True, "synced"),
    ("radarr", "Rename", True, "renamed"),
    ("radarr", "MovieFileDelete", True, "deleted"),
    ("radarr", "MovieDelete", True, "deleted"),
    ("radarr", "Grab", False, "ignored"),
    ("radarr", "Health", False, "ignored"),
]


@pytest.mark.parametrize(("kind", "event", "accepted", "action"), WEBHOOK_TABLE)
async def test_every_event_type(
    client: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    webhook_payload: Payload,
    kind: str,
    event: str,
    accepted: bool,
    action: str,
) -> None:
    prepare(arr_library, kind, event)
    response = await client.post(f"/api/v1/webhook/{kind}", json=webhook_payload(kind, event))
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result["accepted"], result["action"], result["jobIds"]) == (accepted, action, [])
    assert result["eventType"] == event.split("_")[0]
    await check_effect(kind, event)


async def test_download_publishes_media_imported(
    client: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    webhook_payload: Payload,
    event_log: type[EventLog],
) -> None:
    log = event_log(events.EventType.MEDIA_IMPORTED)
    prepare(arr_library, "sonarr", "Download")
    response = await client.post(
        "/api/v1/webhook/sonarr", json=webhook_payload("sonarr", "Download")
    )
    assert response.json()["action"] == "synced"
    row = await file_row("episode", 1103)
    async with session_scope() as session:
        episode = await session.scalar(sa.select(Episode).where(Episode.arr_id == 113))
    assert row and episode
    assert log.of(events.EventType.MEDIA_IMPORTED) == [
        {
            "connectionId": row.connection_id,
            "mediaFileId": row.id,
            "videoPath": row.path,
            "titleKind": "episode",
            "titleId": episode.id,
            "isUpgrade": False,
        }
    ]
    prepare(arr_library, "radarr", "Download_upgrade")
    await client.post("/api/v1/webhook/radarr", json=webhook_payload("radarr", "Download_upgrade"))
    movie_event = log.of(events.EventType.MEDIA_IMPORTED)[1]
    assert (movie_event["titleKind"], movie_event["isUpgrade"]) == ("movie", True)


async def test_webhooks_need_the_api_key(
    app: FastAPI, setup_done: SetupDone, webhook_payload: Payload
) -> None:
    async with make_client(app) as anon:
        for kind in ("sonarr", "radarr"):
            response = await anon.post(
                f"/api/v1/webhook/{kind}", json=webhook_payload(kind, "Test")
            )
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized")
            with_query = await anon.post(
                f"/api/v1/webhook/{kind}",
                params={"apikey": setup_done.api_key},
                json=webhook_payload(kind, "Test"),
            )
            assert with_query.json()["action"] == "test"


async def test_body_over_1_mb_is_413(client: httpx2.AsyncClient, webhook_payload: Payload) -> None:
    payload = webhook_payload("sonarr", "Grab") | {"padding": "x" * (1024 * 1024)}
    response = await client.post("/api/v1/webhook/sonarr", json=payload)
    assert (response.status_code, response.json()["code"]) == (413, "payload_too_large")


async def test_path_outside_the_roots_is_422_and_logged_by_name(
    client: httpx2.AsyncClient, webhook_payload: Payload, caplog: pytest.LogCaptureFixture
) -> None:
    payload = webhook_payload("sonarr", "Download")
    payload["episodeFile"]["path"] = "/srv/private/other-user/Secret Film.mkv"
    with caplog.at_level(logging.WARNING):
        response = await client.post("/api/v1/webhook/sonarr", json=payload)
    assert (response.status_code, response.json()["code"]) == (422, "path_not_allowed")
    assert "/srv/private" not in response.text
    assert "Secret Film.mkv" in caplog.text and "/srv/private" not in caplog.text
    renamed = webhook_payload("radarr", "Rename")
    renamed["renamedMovieFiles"][0]["previousPath"] = "/../../etc/passwd"
    response = await client.post("/api/v1/webhook/radarr", json=renamed)
    assert response.json()["code"] == "path_not_allowed"


async def test_unknown_instance_is_422(
    client: httpx2.AsyncClient, sonarr_url: str, webhook_payload: Payload
) -> None:
    await add_connection("sonarr", sonarr_url, name="Anime")
    payload = webhook_payload("sonarr", "Download") | {"instanceName": "Somewhere Else"}
    response = await client.post("/api/v1/webhook/sonarr", json=payload)
    assert (response.status_code, response.json()["code"]) == (422, "unknown_instance")
    by_name = await client.post(
        "/api/v1/webhook/sonarr",
        json=webhook_payload("sonarr", "Rename") | {"instanceName": "anime"},
    )
    assert by_name.status_code == 200
    by_url = await client.post(
        "/api/v1/webhook/sonarr",
        json=webhook_payload("sonarr", "Rename")
        | {"instanceName": "x", "applicationUrl": sonarr_url + "/"},
    )
    assert by_url.status_code == 422  # both connections share the URL: still ambiguous


async def test_replayed_webhooks_are_idempotent(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    prepare(arr_library, "sonarr", "Download")
    payload = webhook_payload("sonarr", "Download")
    files_before = await count(MediaFile)
    results = [
        (await client.post("/api/v1/webhook/sonarr", json=payload)).json() for _ in range(100)
    ]
    assert {r["action"] for r in results} == {"synced"}
    assert await count(MediaFile) == files_before + 1
    assert results[1]["message"].startswith("Sonarr: 0 added, 0 updated, 0 removed")
    prepare(arr_library, "sonarr", "EpisodeFileDelete")
    delete = webhook_payload("sonarr", "EpisodeFileDelete")
    first = (await client.post("/api/v1/webhook/sonarr", json=delete)).json()
    second = (await client.post("/api/v1/webhook/sonarr", json=delete)).json()
    assert "1 removed" in first["message"] and "0 removed" in second["message"]
    assert second["action"] == "deleted"


async def test_upstream_failure_during_import_is_502(
    client: httpx2.AsyncClient,
    sonarr_mock: Any,
    arr_library: ArrLibrary,
    webhook_payload: Payload,
) -> None:
    prepare(arr_library, "sonarr", "Download")
    sonarr_mock.fail("GET /api/v3/series/1", status=503)
    response = await client.post(
        "/api/v1/webhook/sonarr", json=webhook_payload("sonarr", "Download")
    )
    assert (response.status_code, response.json()["code"]) == (502, "upstream_error")


async def test_missing_event_type_is_422(client: httpx2.AsyncClient) -> None:
    response = await client.post("/api/v1/webhook/radarr", json={"movie": {"id": 1}})
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("instanceName", "x" * 1025),
        ("deleteReason", "x" * 1025),
        ("renamedEpisodeFiles", [{"path": "/x"}] * 1001),
        ("episodeFile", {"path": "/" + "x" * 4096}),
    ],
)
async def test_unbounded_fields_are_422(
    client: httpx2.AsyncClient, webhook_payload: Payload, field: str, value: object
) -> None:
    """SEC-20: every payload field is bounded."""
    payload = webhook_payload("sonarr", "Download") | {field: value}
    response = await client.post("/api/v1/webhook/sonarr", json=payload)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


async def test_rename_never_replaces_a_user_file_at_the_new_name(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    """Issue #121: a user file already sits where the renamed output would go. The app leaves it
    alone (the mock no longer replaces taken names, as Sonarr and Radarr do not), and so does
    Parlarr: its own output keeps the old name and follows the video in the registry."""
    file = arr_library.series[0].episodes[1].file
    assert file is not None and file.id == 1102
    video = file.path.resolve()
    ours = await register_output(video, ".fr.learn.ass", b"Parlarr's output")
    new_name = "Les Escargots de Minuit (2023) - S01E02 - Le Phare.mkv"
    taken = video.with_name(new_name[: -len(".mkv")] + ".fr.learn.ass")
    taken.write_bytes(b"the user's own subtitle")
    arr_library.move(1102, new_name)
    assert ours.read_bytes() == b"Parlarr's output"  # the app could not rename it
    response = await client.post("/api/v1/webhook/sonarr", json=webhook_payload("sonarr", "Rename"))
    assert response.status_code == 200, response.text
    assert response.json()["action"] == "renamed"
    assert taken.read_bytes() == b"the user's own subtitle"
    assert ours.read_bytes() == b"Parlarr's output"
    async with session_scope() as session:
        row = await session.scalar(sa.select(GeneratedFile))
    assert row is not None
    assert (row.path, row.video_path) == (str(ours), str(video.with_name(new_name).resolve()))

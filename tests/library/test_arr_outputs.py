"""Parlarr's outputs follow Sonarr/Radarr Rename and Delete webhooks (02-contracts.md section
15.1, 01-architecture.md section 5 steps 5-7)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.library.sync import LibrarySync
from parlarr.pipeline.outputs import file_status
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.integrations import register_output
from tests.plugins.jobs import put_settings

pytestmark = pytest.mark.anyio

Payload = Callable[[str, str], dict[str, Any]]
EPISODE_FILE = 1102
NEW_NAME = "Les Escargots de Minuit (2023) - S01E02 - Le Phare.mkv"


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


def episode(library: ArrLibrary) -> Path:
    file = library.series[0].episodes[1].file
    assert file is not None and file.id == EPISODE_FILE
    return file.path.resolve()


async def rows() -> dict[str, GeneratedFile]:
    async with session_scope() as session:
        return {r.path: r for r in await session.scalars(sa.select(GeneratedFile))}


async def own_outputs(video: Path) -> tuple[Path, Path]:
    """An unmodified own output and one the user edited afterwards."""
    clean = await register_output(video, ".fr.learn.ass", b"clean")
    edited = await register_output(video, ".fr.learn.column.ass", b"original")
    edited.write_bytes(b"edited by the user")
    return clean, edited


async def post(http: httpx2.AsyncClient, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    response = await http.post(f"/api/v1/webhook/{kind}", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def test_rename_moves_own_outputs_and_unregisters_edited_ones(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    """Acceptance 7."""
    video = episode(arr_library)
    clean, edited = await own_outputs(video)
    # The app renames the video only (our outputs keep the old base name for now).
    new_video = video.with_name(NEW_NAME)
    arr_library.move(EPISODE_FILE, NEW_NAME)
    for path, content in ((clean, b"clean"), (edited, b"edited by the user")):
        path.with_name(NEW_NAME[:-4] + path.name[len(video.stem) :]).unlink()
        path.write_bytes(content)
    result = await post(client, "sonarr", webhook_payload("sonarr", "Rename"))
    assert result["action"] == "renamed" and "1 output(s) renamed" in result["message"]
    moved = new_video.with_name(new_video.stem + ".fr.learn.ass")
    assert moved.read_bytes() == b"clean" and not clean.exists()
    assert edited.read_bytes() == b"edited by the user"  # left alone ...
    registry = await rows()
    assert set(registry) == {str(moved)}  # ... and only unregistered
    assert registry[str(moved)].video_path == str(new_video.resolve())


async def test_rename_follows_outputs_the_app_already_renamed(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    video = episode(arr_library)
    await register_output(video, ".fr.learn.ass", b"clean")
    arr_library.move(EPISODE_FILE, NEW_NAME)  # Sonarr renames subtitle extra files too
    await post(client, "sonarr", webhook_payload("sonarr", "Rename"))
    moved = video.with_name(NEW_NAME[:-4] + ".fr.learn.ass")
    assert list(await rows()) == [str(moved)] and moved.read_bytes() == b"clean"


async def test_file_delete_removes_own_outputs_but_not_edited_ones(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    video = episode(arr_library)
    clean, edited = await own_outputs(video)
    arr_library.remove(EPISODE_FILE)
    result = await post(client, "sonarr", webhook_payload("sonarr", "EpisodeFileDelete"))
    assert result["action"] == "deleted"
    assert not clean.exists() and edited.read_bytes() == b"edited by the user"
    assert await rows() == {}
    replay = await post(client, "sonarr", webhook_payload("sonarr", "EpisodeFileDelete"))
    assert "deleted" not in replay["message"].split(";")[-1]  # SEC-25: nothing deleted twice


async def test_upgrade_delete_keeps_outputs_which_become_out_of_date(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    video = episode(arr_library)
    clean = await register_output(video)
    arr_library.remove(EPISODE_FILE)
    await post(
        client,
        "sonarr",
        webhook_payload("sonarr", "EpisodeFileDelete") | {"deleteReason": "upgrade"},
    )
    assert clean.read_bytes() == b"ass"
    (row,) = (await rows()).values()
    assert file_status(row, edited_at=None, rendered_at=None) == "out_of_date"


async def test_setting_off_keeps_outputs(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    await put_settings("media_management", deleteOutputsWithMedia=False)
    video = episode(arr_library)
    clean = await register_output(video)
    arr_library.remove(EPISODE_FILE)
    await post(client, "sonarr", webhook_payload("sonarr", "EpisodeFileDelete"))
    assert clean.exists() and len(await rows()) == 1


async def test_title_delete_follows_deleted_files(
    client: httpx2.AsyncClient, arr_library: ArrLibrary, webhook_payload: Payload
) -> None:
    belaya = arr_library.movies[3].file
    assert belaya is not None
    kept = await register_output(belaya.path.resolve())
    await post(client, "radarr", webhook_payload("radarr", "MovieDelete"))  # deletedFiles: false
    assert kept.exists()
    tokyo = arr_library.series[1].episodes[0].file  # SeriesDelete names Tokyo Bento Club
    assert tokyo is not None
    removed = await register_output(tokyo.path.resolve())
    await post(client, "sonarr", webhook_payload("sonarr", "SeriesDelete"))  # deletedFiles: true
    assert not removed.exists() and list(await rows()) == [str(kept)]

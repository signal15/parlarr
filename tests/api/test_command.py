"""``POST /api/v1/command`` over HTTP (02-contracts.md section 13.2; SEC-25)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.jobs import workers
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import make_job

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    media_management: Callable[..., Awaitable[None]],
) -> AsyncIterator[httpx2.AsyncClient]:
    """Library root mapped from ``/data``; worker lanes stopped so queued jobs stay queued."""
    await workers.stop(grace=1.0)
    root = str(arr_library.media_root)
    await media_management(roots=[root], mappings=[("/data", root)])
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


def remote(library: ArrLibrary, path: Path) -> str:
    return "/data" + str(path)[len(str(library.media_root)) :]


def film(library: ArrLibrary) -> Path:
    file = library.movies[0].file
    assert file is not None
    return file.path


async def job_row(job_id: int) -> Job:
    async with session_scope() as session:
        found = await session.get(Job, job_id)
        assert found is not None
        return found


async def command(http: httpx2.AsyncClient, **body: Any) -> httpx2.Response:
    return await http.post("/api/v1/command", json=body)


async def test_command_needs_the_key(
    setup_done: SetupDone, anon_client: httpx2.AsyncClient
) -> None:
    response = await anon_client.post("/api/v1/command", json={"name": "CancelJob", "jobId": 1})
    assert response.status_code == 401


async def test_every_command_name(client: httpx2.AsyncClient, arr_library: ArrLibrary) -> None:
    """Acceptance 6: the command union, one row per name."""
    path = remote(arr_library, film(arr_library))
    sonarr = await store.create("sonarr", "Sonarr", True, {"baseUrl": "http://sonarr:8989"})
    cancellable = await make_job("queued")
    table: list[tuple[dict[str, Any], str, dict[str, Any]]] = [
        ({"name": "Generate", "path": path, "language": "fr", "layout": "column"}, "generate",
         {"language": "fr", "layout": "column", "regenerate": False}),
        ({"name": "Regenerate", "path": path, "language": "es"}, "generate",
         {"regenerate": True}),
        ({"name": "Probe", "path": path}, "probe", {}),
        ({"name": "LibrarySync", "connectionId": sonarr.id, "full": True}, "library_sync",
         {"connection_id": sonarr.id, "full": True}),
        ({"name": "RunTask", "task": "cleanup"}, "cleanup", {"manual": True}),
    ]  # fmt: skip
    for body, job_type, expected in table:
        response = await command(client, **body)
        assert response.status_code == 200, (body, response.text)
        result = response.json()
        assert result["name"] == body["name"] and len(result["jobIds"]) == 1
        job = await job_row(result["jobIds"][0])
        assert job.type == job_type and job.requested_by in ("api", "ui")
        assert {k: job.payload[k] for k in expected} == expected, body
        if "path" in body:
            assert job.video_path == str(film(arr_library).resolve())
    cancelled = await command(client, name="CancelJob", jobId=cancellable.id)
    assert cancelled.json()["jobIds"] == [cancellable.id]
    assert (await job_row(cancellable.id)).status == "cancelled"


async def test_generate_maps_validates_and_dedupes(
    client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    local = str(film(arr_library))
    first = (await command(client, name="Generate", path=local, language="fr")).json()
    again = await command(
        client, name="Generate", path=remote(arr_library, film(arr_library)), language="fr"
    )
    assert again.json()["jobIds"] == first["jobIds"]  # already local or mapped: the same job
    assert "already queued" in again.json()["message"]
    outside = await command(client, name="Generate", path="/srv/other/film.mkv")
    assert outside.status_code == 403 and outside.json()["code"] == "path_not_allowed"
    escape = await command(client, name="Probe", path="/data/movies/../../../etc/passwd")
    assert escape.status_code == 403
    missing = await command(client, name="Probe", path="/data/movies/none.mkv")
    assert missing.status_code == 422 and missing.json()["code"] == "file_missing"


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Delete", "path": "/data/x.mkv"},
        {"name": "Generate"},
        {"name": "Generate", "path": "/data/x.mkv", "language": "klingon"},
        {"name": "CancelJob", "jobId": "seven"},
        {"name": "RunTask", "task": "x" * 65},
    ],
)
async def test_invalid_commands_answer_422(
    client: httpx2.AsyncClient, body: dict[str, Any]
) -> None:
    assert (await command(client, **body)).status_code == 422


async def test_command_errors(client: httpx2.AsyncClient) -> None:
    bazarr = await store.create("bazarr", "Bazarr", True, {"baseUrl": "http://bazarr:6767"})
    wrong_kind = await command(client, name="LibrarySync", connectionId=bazarr.id)
    assert wrong_kind.status_code == 422
    assert (await command(client, name="RunTask", task="nope")).status_code == 404
    assert (await command(client, name="CancelJob", jobId=999)).status_code == 404
    done = await make_job("completed")
    assert (await command(client, name="CancelJob", jobId=done.id)).status_code == 409

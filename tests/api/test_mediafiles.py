"""``GET /api/v1/mediafiles/{id}`` (PR-16): the file, its tracks with gate verdicts, the source
plan, outputs, cue sets, jobs and cost for title detail (acceptance 4)."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.library import Episode, MediaFile, Movie
from parlarr.db.models.pipeline import GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import save_cue_set
from tests.mocks.arr_library import ArrLibrary
from tests.pipeline.test_cuestore import PLAN, cue
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.jobs import make_job, put_settings, wait_status, wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def synced(
    client: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> httpx2.AsyncClient:
    await media_management(roots=[arr_library.media_root])
    await put_settings("languages", nativeLanguage="en", learningLanguages=[{"code": "fr"}])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    response = await client.post("/api/v1/library/sync", json={"full": True})
    job = await wait_status(response.json()["id"], "completed", "failed", timeout=20)
    assert job.status == "completed", job.error_message
    return client


async def file_of(title: str) -> MediaFile:
    async with session_scope() as session:
        file = await session.scalar(
            sa.select(MediaFile)
            .join(Movie, Movie.id == MediaFile.movie_id)
            .where(Movie.title == title)
        )
    assert file is not None
    return file


async def test_mediafile_route_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.get("/api/v1/mediafiles/1")
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_unknown_file_is_404(client: httpx2.AsyncClient) -> None:
    response = await client.get("/api/v1/mediafiles/999")
    assert (response.status_code, response.json()["code"]) == (404, "not_found")
    oversized = await client.get(f"/api/v1/mediafiles/{2**70}")  # SEC-20: 422, not a 500
    assert (oversized.status_code, oversized.json()["code"]) == (422, "validation_error")


async def test_detail_lists_outputs_cue_sets_jobs_and_cost(
    synced: httpx2.AsyncClient,
) -> None:
    file = await file_of("Le Dernier Croissant")
    async with session_scope() as session:
        cue_set_id = await save_cue_set(
            file.path, "fr", None, PLAN, [cue(0), cue(1, flags=["low_confidence"])], session
        )
    output = Path(file.path).with_name(Path(file.path).stem + ".fr.learn.ass")
    output.write_bytes(b"[Script Info]\n")
    async with session_scope() as session:
        session.add(
            GeneratedFile(
                path=str(output),
                video_path=file.path,
                language="fr",
                kind="ass",
                layout="inline",
                sha256=hashlib.sha256(b"[Script Info]\n").hexdigest(),
                size=output.stat().st_size,
                video_size=Path(file.path).stat().st_size,
                video_mtime_ns=Path(file.path).stat().st_mtime_ns,
                cue_set_id=cue_set_id,
            )
        )
    job = await make_job(
        "completed",
        type="generate",
        lane="media",
        title="Le Dernier Croissant (2022)",
        video_path=file.path,
        language="fr",
        cost_microusd=125_000,
    )

    async def probed() -> bool:
        async with session_scope() as session:
            return await session.get(ProbeResultRow, file.path) is not None

    # The sync enqueues the probe as its own low-priority job: wait for it, not just the sync.
    await wait_until(probed, timeout=20)
    response = await synced.get(f"/api/v1/mediafiles/{file.id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["file"]["path"] == file.path and body["file"]["audioLanguages"] == ["fr"]
    assert (body["titleKind"], body["displayTitle"]) == ("movie", "Le Dernier Croissant (2022)")
    assert body["probe"]["videoPath"] == file.path  # sync probes the file (PR-17)
    assert [(o["path"], o["layout"], o["status"]) for o in body["outputs"]] == [
        (str(output), "inline", "ok")
    ]
    assert [(c["id"], c["cueCount"], c["flaggedCount"]) for c in body["cueSets"]] == [
        (cue_set_id, 2, 1)
    ]
    assert job.id in [j["id"] for j in body["jobs"]] and body["costUsd"] == 0.125


async def test_episode_file_is_named_after_its_episode(synced: httpx2.AsyncClient) -> None:
    async with session_scope() as session:
        episode = await session.scalar(
            sa.select(Episode).where(
                Episode.title == "La Pluie", Episode.media_file_id.is_not(None)
            )
        )
    assert episode is not None
    body = (await synced.get(f"/api/v1/mediafiles/{episode.media_file_id}")).json()
    assert (body["titleKind"], body["titleId"]) == ("episode", episode.id)
    assert body["displayTitle"] == "Les Escargots de Minuit S01E01 · La Pluie"


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_detail_shows_a_rejected_forced_track_and_the_source_chain(
    synced: httpx2.AsyncClient,
) -> None:
    """Acceptance 4 (lesson 1): after a probe, the forced French track is listed as rejected
    with its reasons, and the plan names the chosen source and the skipped ones."""
    file = await file_of("Le Dernier Croissant")
    probe = await synced.get("/api/v1/probe", params={"videoPath": file.path})
    assert probe.status_code == 200, probe.text
    body = (await synced.get(f"/api/v1/mediafiles/{file.id}")).json()
    assert body["probe"]["videoPath"] == file.path
    assert [t["index"] for t in body["probe"]["tracks"] if t["kind"] == "subtitle"][:2] == [2, 3]
    verdicts = {v["ref"].get("streamIndex"): v for v in body["verdicts"]["fr"]}
    forced = verdicts[3]
    assert forced["accepted"] is False
    assert {r["code"] for r in forced["reasons"]} >= {
        "forced_flag",
        "title_keyword",
    }  # metadata-only gate
    assert verdicts[2]["accepted"] is True
    plan = body["plan"]
    assert (plan["language"], plan["primary"]["kind"]) == ("fr", "embedded")
    assert plan["primary"]["ref"]["streamIndex"] == 2

    # The file changed since the probe: the detail stops showing the stale probe. (The media
    # is hard-linked from a shared cache: replace the link instead of writing through it.)
    video = Path(file.path)
    data = video.read_bytes()
    video.unlink()
    video.write_bytes(data + b"\0")
    stale = (await synced.get(f"/api/v1/mediafiles/{file.id}")).json()
    assert (stale["probe"], stale["plan"]) == (None, None)

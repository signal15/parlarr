"""``POST /api/v1/cuesets/{id}/render`` (PR-16, build plan P3): re-render a stored cue set, as
title detail "Change layout" does (acceptance 6)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.core.languages import Language
from parlarr.core.models import Cue
from parlarr.db.models.jobs import Job, JobStage
from parlarr.db.models.library import MediaFile, Movie
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.jobs import registry
from parlarr.jobs.payloads import JobType
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.pipeline.stages import render as render_stage
from parlarr.settings.sections.output_style import OutputStyleSettings
from parlarr.settings.sections.translation import TranslationSettings
from tests.mocks.llm_responder import LlmMockServer
from tests.pipeline.test_cuestore import PLAN, cue
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings, wait_status
from tests.plugins.pipeline import configure
from tests.plugins.synth import SynthFactory

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def add_movie(video: Path) -> int:
    """An invented film in the library that owns ``video``."""
    connection = await store.create("radarr", "Radarr", True, {"baseUrl": "http://radarr:7878"})
    async with session_scope() as session:
        movie = Movie(
            connection_id=connection.id,
            arr_id=1,
            title="Invented Film",
            sort_title="invented film",
            year=2021,
            path=str(video.parent),
            original_language="fr",
            monitored=True,
            has_file=True,
        )
        session.add(movie)
        await session.flush()
        session.add(
            MediaFile(
                connection_id=connection.id,
                arr_file_id=1,
                kind="movie",
                movie_id=movie.id,
                path=str(video),
                size=video.stat().st_size,
            )
        )
        return movie.id


async def test_render_route_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.post("/api/v1/cuesets/1/render", json={})
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_render_queues_a_render_only_job(client: httpx2.AsyncClient, tmp_path: Path) -> None:
    registry._handlers.pop(JobType.GENERATE, None)  # queued jobs wait; nothing runs
    root = tmp_path / "media"
    root.mkdir()
    video = root / "Invented Film (2021).mkv"
    video.write_bytes(b"video")
    await put_settings("media_management", libraryRoots=[str(root)])
    movie_id = await add_movie(video)
    async with session_scope() as session:
        cue_set_id = await save_cue_set(str(video), "fr", None, PLAN, [cue(0)], session)

    missing = await client.post("/api/v1/cuesets/999/render", json={})
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    oversized = await client.post(f"/api/v1/cuesets/{2**70}/render", json={})  # SEC-20
    assert (oversized.status_code, oversized.json()["code"]) == (422, "validation_error")
    bad = await client.post(f"/api/v1/cuesets/{cue_set_id}/render", json={"layout": "sideways"})
    assert (bad.status_code, bad.json()["code"]) == (422, "validation_error")

    response = await client.post(f"/api/v1/cuesets/{cue_set_id}/render", json={"layout": "both"})
    assert response.status_code == 200, response.text
    ref = response.json()
    assert (ref["created"], ref["status"]) == (True, "queued")
    async with session_scope() as session:
        job = await session.get(Job, ref["id"])
    assert job is not None
    assert (job.type, job.priority, job.requested_by) == ("generate", 10, "ui")
    assert job.title == "Invented Film (2021) · re-render (fr)"
    assert job.payload["from_cue_set_id"] == cue_set_id
    assert (job.payload["layout"], job.payload["language"]) == ("both", "fr")
    assert (job.payload["title_kind"], job.payload["title_id"]) == ("movie", movie_id)
    again = await client.post(f"/api/v1/cuesets/{cue_set_id}/render", json={})
    assert (again.json()["id"], again.json()["created"]) == (ref["id"], False)  # deduplicated


async def test_render_refuses_videos_outside_the_roots_or_gone(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    root = tmp_path / "media"
    root.mkdir()
    outside = tmp_path / "elsewhere.mkv"
    outside.write_bytes(b"video")
    gone = root / "Gone.mkv"
    await put_settings("media_management", libraryRoots=[str(root)])
    async with session_scope() as session:
        outside_set = await save_cue_set(str(outside), "fr", None, PLAN, [cue(0)], session)
        gone_set = await save_cue_set(str(gone), "fr", None, PLAN, [cue(0)], session)
    forbidden = await client.post(f"/api/v1/cuesets/{outside_set}/render", json={})
    assert (forbidden.status_code, forbidden.json()["code"]) == (403, "path_not_allowed")
    assert str(outside) not in forbidden.text
    missing = await client.post(f"/api/v1/cuesets/{gone_set}/render", json={})
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    async with session_scope() as session:
        assert await session.scalar(sa.select(sa.func.count(Job.id))) == 0


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_change_layout_rerenders_without_an_llm_request(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    anthropic_mock: LlmMockServer,
    whisper_url: str,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance 6: storing a layout override, then re-rendering the current cue set (no layout
    in the request: the override applies through the lookup), writes only the new layout's
    output, runs only render and write, and asks the LLM nothing."""

    def fake_column(
        cues: Sequence[Cue], style: OutputStyleSettings, language: Language, title: str
    ) -> str:
        return f"[Script Info]\nTitle: column {len(cues)} cues\n"  # no fonts needed

    monkeypatch.setattr(render_stage, "render_column", fake_column)
    await configure([str(tmp_path)], translation_settings, whisper_url)
    media = synth_media_factory()
    movie_id = await add_movie(media.video)
    generated = await client.post(
        "/api/v1/generate", json={"videoPaths": [str(media.video)], "language": "fr"}
    )
    first = await wait_status(generated.json()["jobs"][0]["id"], "completed", "failed", timeout=60)
    assert first.status == "completed", (first.error_code, first.error_message)
    assert first.result is not None
    inline = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    inline_bytes = inline.read_bytes()
    current = (await client.get("/api/v1/cuesets", params={"videoPath": str(media.video)})).json()
    assert [(s["id"], s["isCurrent"]) for s in current] == [(first.result["cue_set_id"], True)]

    override = await client.put(f"/api/v1/movies/{movie_id}", json={"layoutOverride": "column"})
    assert override.json()["layoutOverride"] == "column"
    anthropic_mock.reset()
    queued = await client.post(f"/api/v1/cuesets/{current[0]['id']}/render", json={})
    assert queued.status_code == 200, queued.text
    job = await wait_status(queued.json()["id"], "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)

    # One layout keeps the default name, so the column file replaces Parlarr's own inline file
    # (a re-render is an explicit request, 01-architecture.md section 5).
    assert job.result is not None and job.result["outputs"] == [str(inline)]
    assert inline.read_bytes() == "\ufeff[Script Info]\nTitle: column 28 cues\n".encode()
    assert inline.read_bytes() != inline_bytes
    assert anthropic_mock.calls_to("POST", "/v1/messages") == []
    async with session_scope() as session:
        stages = set(
            await session.scalars(sa.select(JobStage.stage).where(JobStage.job_id == job.id))
        )
    assert stages == {"render", "write"}
    outputs = (await client.get("/api/v1/outputs", params={"videoPath": str(media.video)})).json()
    assert [(o["path"], o["layout"], o["status"]) for o in outputs] == [
        (str(inline), "column", "ok")
    ]

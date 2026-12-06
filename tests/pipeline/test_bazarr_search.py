"""Issue #130 over HTTP with a connected Bazarr: a provider search (and its wait) happens only
when Bazarr is the primary or the Hybrid reference, never while the fallbacks are listed; the
estimate (POST /estimate), the preview (GET /probe) and the job select the same source; the
estimate keeps the cue count a job read once a preview has judged the file again (spec section
1 lesson 10: estimates before running). Issue #198: the search wait still finds the subtitle when
Bazarr closes an idle connection between two polls."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.jobs import Job, JobStage
from parlarr.db.models.library import Episode, MediaFile
from parlarr.db.session import session_scope
from parlarr.integrations import bazarr as bazarr_module
from parlarr.integrations.connections import store
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.transcribe import remote
from tests.mocks.arr_library import ArrLibrary
from tests.mocks.bazarr import BazarrMock
from tests.mocks.whisper import WhisperMock
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.integrations import BAZARR_KEY
from tests.plugins.jobs import put_settings, wait_status
from tests.plugins.pipeline import FINAL, configure
from tests.synth.media import write_srt
from tests.synth.timeline import script

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

MOVIE = 1  # Le Dernier Croissant: an accepted embedded French SubRip track
EPISODE = 112  # Les Escargots de Minuit S01E02: French audio only


@pytest.fixture
async def http(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    bazarr_url: str,
    whisper_url: str,
    translation_settings: TranslationSettings,
    media_management: Callable[..., Awaitable[None]],
) -> AsyncIterator[httpx2.AsyncClient]:
    """The synced invented library with transcription, translation and a Bazarr connection
    that searches on missing (its default)."""
    await configure([str(arr_library.media_root)], translation_settings, whisper_url)
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    await store.create("bazarr", "Bazarr", True, {"baseUrl": bazarr_url, "apiKey": BAZARR_KEY})
    async with make_client(app, api_key=setup_done.api_key) as client:
        response = await client.post("/api/v1/library/sync", json={"full": True})
        job = await wait_status(response.json()["id"], "completed", "failed", timeout=20)
        assert job.status == "completed", job.error_message
        yield client


def movie_path(library: ArrLibrary) -> str:
    movie = library.movie_by_id(MOVIE)
    assert movie is not None and movie.file is not None
    return str(movie.file.path.resolve())


def episode_path(library: ArrLibrary) -> str:
    file = library.series[0].episodes[1].file
    assert file is not None
    return str(file.path.resolve())


async def generate(http: httpx2.AsyncClient, path: str) -> Job:
    response = await http.post("/api/v1/generate", json={"videoPaths": [path], "language": "fr"})
    assert response.status_code == 200, response.text
    (job,) = response.json()["jobs"]
    return await wait_status(job["id"], *FINAL, timeout=60)


async def sources(http: httpx2.AsyncClient, path: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The estimate of the file and the plan GET /probe shows for it."""
    body = {"videoPaths": [path], "language": "fr"}
    estimate = await http.post("/api/v1/estimate", json=body)
    assert estimate.status_code == 200, estimate.text
    preview = await http.get("/api/v1/probe", params={"videoPath": path, "language": "fr"})
    assert preview.status_code == 200, preview.text
    return estimate.json()["items"][0]["estimate"], preview.json()["plan"]


async def select_seconds(job_id: int) -> float:
    async with session_scope() as session:
        stage = await session.get(JobStage, (job_id, "select"))
    assert stage is not None and stage.started_at and stage.finished_at
    return (stage.finished_at - stage.started_at).total_seconds()


async def test_embedded_track_and_search_on_missing_make_no_bazarr_search_and_no_wait(
    http: httpx2.AsyncClient, arr_library: ArrLibrary, bazarr_mock: BazarrMock
) -> None:
    """Bazarr comes after the accepted embedded track, so it is only listed as a fallback: no
    PATCH search although one would find a subtitle, and select ends long before the first
    5 s poll a search would wait for."""
    bazarr_mock.search_results.add(("movie", MOVIE, "fr"))
    job = await generate(http, movie_path(arr_library))
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "hybrid"
    assert bazarr_mock.calls_to("PATCH", "*") == []
    assert bazarr_mock.calls_to("GET", "/api/movies")  # listed for the display-only fallbacks
    assert await select_seconds(job.id) < bazarr_module.SEARCH_POLL_SECONDS


async def test_lesson10_audio_only_with_bazarr_estimate_probe_and_job_agree(
    http: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    bazarr_mock: BazarrMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An audio-only episode Bazarr has nothing for: the estimate and the preview plan Whisper
    without asking Bazarr to search, and the job, whose search as the Hybrid reference finds
    nothing, runs Whisper too. Only the job searches, once."""
    monkeypatch.setattr(bazarr_module, "SEARCH_POLL_SECONDS", 0.01)
    monkeypatch.setattr(bazarr_module, "SEARCH_WAIT_SECONDS", 0.2)
    path = episode_path(arr_library)
    estimate, plan = await sources(http, path)
    assert bazarr_mock.calls_to("PATCH", "*") == []
    job = await generate(http, path)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    assert estimate["sourceKind"] == plan["primary"]["kind"] == job.result["source_kind"]
    assert job.result["source_kind"] == "whisper"
    assert len(bazarr_mock.calls_to("PATCH", "/api/episodes/subtitles")) == 1


async def test_lesson10_subtitle_bazarr_wrote_after_the_probe_is_planned_by_all_three(
    http: httpx2.AsyncClient, arr_library: ArrLibrary, bazarr_mock: BazarrMock
) -> None:
    """Bazarr writes a French subtitle next to an already probed video (its size and mtime do
    not change): the estimate, the preview and the job all plan Hybrid with it as a sidecar
    reference, and nothing asks Bazarr to search."""
    path = episode_path(arr_library)
    _, before = await sources(http, path)  # stores the probe, without the subtitle
    assert before["primary"]["kind"] == "whisper"
    video = Path(path)
    subtitle = video.with_name(video.stem + ".fr.srt")
    write_srt(subtitle, [(a, b, line["text"]) for a, b, line in script("fr")])
    bazarr_mock.subtitles[("episode", EPISODE)] = [bazarr_mock.subtitle(subtitle, "fr")]
    estimate, plan = await sources(http, path)
    job = await generate(http, path)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    assert estimate["sourceKind"] == plan["primary"]["kind"] == job.result["source_kind"]
    assert job.result["source_kind"] == "hybrid"
    assert plan["reference"]["kind"] == "sidecar"
    assert bazarr_mock.calls_to("PATCH", "*") == []


@pytest.mark.parametrize("hybrid", [False, True])
async def test_lesson10_bazarr_before_sidecar_estimate_probe_and_job_agree_without_a_wait(
    http: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    bazarr_mock: BazarrMock,
    monkeypatch: pytest.MonkeyPatch,
    hybrid: bool,
) -> None:
    """Review round 1 of issue #130: with Bazarr before Sidecar in the priority list, the
    subtitle Bazarr lists next to the video is the Bazarr primary (or the Hybrid reference) of
    the estimate, the preview and the job alike; Bazarr lists it, so nothing searches and the
    estimate adds no search wait."""
    monkeypatch.setattr(bazarr_module, "SEARCH_WAIT_SECONDS", 100_000)
    kinds = ["hybrid", "bazarr", "sidecar", "embedded", "whisper", "ocr"]
    disabled = {"ocr"} if hybrid else {"ocr", "hybrid"}
    await put_settings(
        "sources", priority=[{"kind": k, "enabled": k not in disabled} for k in kinds]
    )
    path = episode_path(arr_library)
    video = Path(path)
    subtitle = video.with_name(video.stem + ".fr.srt")
    write_srt(subtitle, [(a, b, line["text"]) for a, b, line in script("fr")])
    bazarr_mock.subtitles[("episode", EPISODE)] = [bazarr_mock.subtitle(subtitle, "fr")]
    estimate, plan = await sources(http, path)
    assert estimate["durationSeconds"] < 100_000
    job = await generate(http, path)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    assert estimate["sourceKind"] == plan["primary"]["kind"] == job.result["source_kind"]
    if hybrid:
        assert (job.result["source_kind"], plan["reference"]["kind"]) == ("hybrid", "bazarr")
    else:
        assert job.result["source_kind"] == "bazarr"
    assert bazarr_mock.calls_to("PATCH", "*") == []
    assert await select_seconds(job.id) < bazarr_module.SEARCH_POLL_SECONDS


async def test_lesson10_bazarr_before_sidecar_file_bazarr_cannot_be_asked_about_plans_sidecar(
    http: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    bazarr_mock: BazarrMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 2 of issue #130: with Bazarr before Sidecar, a sidecar next to a file
    without an *arr id (its episode link is gone, so a job cannot ask Bazarr about it) is the
    Sidecar primary of the estimate, the preview and the job alike, with no search and no
    search wait in the estimate."""
    monkeypatch.setattr(bazarr_module, "SEARCH_WAIT_SECONDS", 100_000)
    kinds = ["hybrid", "bazarr", "sidecar", "embedded", "whisper", "ocr"]
    await put_settings(
        "sources", priority=[{"kind": k, "enabled": k not in {"ocr", "hybrid"}} for k in kinds]
    )
    path = episode_path(arr_library)
    async with session_scope() as session:
        file_id = await session.scalar(sa.select(MediaFile.id).where(MediaFile.path == path))
        await session.execute(
            sa.update(Episode).where(Episode.media_file_id == file_id).values(media_file_id=None)
        )
    video = Path(path)
    subtitle = video.with_name(video.stem + ".fr.srt")
    write_srt(subtitle, [(a, b, line["text"]) for a, b, line in script("fr")])
    estimate, plan = await sources(http, path)
    assert estimate["durationSeconds"] < 100_000
    job = await generate(http, path)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None
    assert estimate["sourceKind"] == plan["primary"]["kind"] == job.result["source_kind"]
    assert job.result["source_kind"] == "sidecar"
    assert bazarr_mock.calls_to("PATCH", "*") == []


async def test_lesson10_estimate_cue_count_survives_a_fallback_job_and_a_preview(
    http: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    whisper_mock: WhisperMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transcription server fails, so the Hybrid job falls back to the embedded track
    (D-A9) and stores its real cue count; a later GET /probe judges the embedded track on
    metadata only, and the estimate still uses the count the job read."""
    monkeypatch.setattr(remote, "RETRY_BACKOFF_S", 0.0)
    whisper_mock.fail("POST /v1/audio/transcriptions", status=503, times=None)
    path = movie_path(arr_library)
    job = await generate(http, path)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "embedded"
    estimate, plan = await sources(http, path)
    reference = next(v for v in plan["verdicts"] if v["ref"] == plan["reference"]["ref"])
    assert reference["provisional"]  # the preview did not read the embedded track
    assert estimate["cueCount"] == job.result["cue_count"] == 28


@asynccontextmanager
async def keepalive_race(target: str, idle_s: float) -> AsyncIterator[str]:
    """A TCP proxy in front of ``target`` that drops a connection without an answer when a
    request arrives after the connection sat idle for ``idle_s``. A server does this when its
    keep-alive timeout fires just as a client reuses the connection (uvicorn's timeout is 5 s,
    the same as the search poll interval)."""
    url = urlsplit(target)
    loop = asyncio.get_running_loop()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream_reader, upstream_writer = await asyncio.open_connection(url.hostname, url.port)
        last = loop.time()

        async def answers() -> None:
            nonlocal last
            while data := await upstream_reader.read(65536):
                writer.write(data)
                await writer.drain()
                last = loop.time()

        task = asyncio.create_task(answers())
        try:
            while (data := await reader.read(65536)) and loop.time() - last < idle_s:
                upstream_writer.write(data)
                await upstream_writer.drain()
                last = loop.time()
        finally:
            task.cancel()
            upstream_writer.close()
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


async def test_search_wait_survives_a_keepalive_timeout_between_polls(
    http: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    bazarr_mock: BazarrMock,
    bazarr_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #198: Bazarr closes the search's connection after it has been idle for longer
    than its keep-alive timeout, just as the next poll would reuse it. Each poll opens its own
    connection, so the wait finds the subtitle the search wrote, and the Hybrid job uses it
    as its reference."""
    monkeypatch.setattr(bazarr_module, "SEARCH_POLL_SECONDS", 1.0)
    bazarr_mock.search_results.add(("episode", EPISODE, "fr"))
    (row,) = await store.list(kind="bazarr")
    async with keepalive_race(bazarr_url, idle_s=0.5) as proxy:
        config = {"baseUrl": proxy, "apiKey": BAZARR_KEY}
        await store.update(row.id, name=row.name, enabled=True, config=config)
        path = episode_path(arr_library)
        job = await generate(http, path)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.result is not None and job.result["source_kind"] == "hybrid"
    assert len(bazarr_mock.calls_to("PATCH", "/api/episodes/subtitles")) == 1
    assert Path(path).with_name(Path(path).stem + ".fr.srt").is_file()

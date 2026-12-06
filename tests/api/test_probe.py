"""``GET /api/v1/probe``: tracks, metadata-only gate verdicts and the source plan."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core import ffmpeg
from parlarr.db.models.pipeline import ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.pipeline import select
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.sources.models import TrackVerdict
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings, wait_status
from tests.plugins.pipeline import configure
from tests.plugins.synth import SynthFactory

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def video(client: httpx2.AsyncClient, synth_media_factory: SynthFactory) -> Path:
    media = synth_media_factory()
    await put_settings("media_management", libraryRoots=[str(media.video.parent)])
    await put_settings("languages", nativeLanguage="en", learningLanguages=[{"code": "fr"}])
    return media.video


async def test_probe_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.get("/api/v1/probe", params={"videoPath": "/x.mkv"})
    assert response.status_code == 401


async def test_probe_outside_the_roots_is_forbidden(client: httpx2.AsyncClient) -> None:
    response = await client.get("/api/v1/probe", params={"videoPath": "/etc/passwd"})
    assert (response.status_code, response.json()["code"]) == (403, "path_not_allowed")


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_probe_returns_verdicts_and_plan(client: httpx2.AsyncClient, video: Path) -> None:
    response = await client.get("/api/v1/probe", params={"videoPath": str(video)})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["language"] == "fr"  # the learning language among the audio languages
    assert body["probe"]["videoPath"] == str(video)
    assert body["plan"]["primary"]["kind"] == "embedded"
    forced = next(v for v in body["verdicts"] if v["label"].endswith("(forced)"))
    assert not forced["accepted"]
    assert forced["reasons"][0]["code"] == "forced_flag"
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, str(video))
    assert row is not None and row.verdicts["fr"][0]["language"] == "fr"
    first = row.probed_at
    cached = await client.get("/api/v1/probe", params={"videoPath": str(video)})
    assert cached.status_code == 200
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, str(video))
    assert row is not None and row.probed_at == first  # unchanged file: cached
    await client.get("/api/v1/probe", params={"videoPath": str(video), "refresh": "true"})
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, str(video))
    assert row is not None and row.probed_at >= first


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_probe_language_and_errors(client: httpx2.AsyncClient, video: Path) -> None:
    german = await client.get("/api/v1/probe", params={"videoPath": str(video), "language": "de"})
    assert german.status_code == 200
    assert german.json()["plan"]["primary"]["kind"] == "sidecar"  # the German WebVTT sidecar
    bad = await client.get("/api/v1/probe", params={"videoPath": str(video), "language": "xx-q"})
    assert bad.status_code == 400
    missing = await client.get(
        "/api/v1/probe", params={"videoPath": str(video.with_name("gone.mkv"))}
    )
    assert missing.status_code == 404
    await put_settings("languages", nativeLanguage="en", learningLanguages=[])
    unresolved = await client.get("/api/v1/probe", params={"videoPath": str(video)})
    assert unresolved.json()["language"] is None
    assert unresolved.json()["plan"] is None


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_concurrent_probes_of_one_file_all_succeed(
    client: httpx2.AsyncClient, video: Path
) -> None:
    """Issue #160: requests for a file nobody probed yet and the probe job's own store of it
    run at once; none of them fails on the unique ``probe_results.video_path``."""
    params = {"videoPath": str(video)}
    responses, probed = await asyncio.gather(
        asyncio.gather(*(client.get("/api/v1/probe", params=params) for _ in range(6))),
        select.probe_video(video),  # what a post-sync or debounced probe job runs
    )
    assert [r.status_code for r in responses] == [200] * 6, responses[0].text
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, str(video))
    assert row is not None and row.size == probed.size
    assert row.verdicts["fr"]  # same file: the concurrent stores kept the requests' verdicts


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg", "anthropic_mock")
async def test_lesson3_bilingual_track_a_job_used_stays_accepted_in_the_probe(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    whisper_url: str,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
) -> None:
    """Issue #175: a Chinese-tagged track whose cues carry Chinese and French lines and whose
    title names French only by its native name. A job reads and uses it; GET /probe afterwards
    judges it on metadata, reports it accepted and bilingual, and keeps the job's final
    verdict stored."""
    media = synth_media_factory()
    video = tmp_path / "bilingual" / media.video.name
    video.parent.mkdir()
    await ffmpeg.run(
        [
            *("ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(media.video)),
            *("-map", "0:v", "-map", "0:a", "-map", f"0:{media.streams['zh_fr']}", "-c", "copy"),
            *("-metadata:s:s:0", "language=chi", "-metadata:s:s:0", "title=中文 / Français"),
            str(video),
        ],
        timeout=60,
    )
    await configure([str(tmp_path)], translation_settings, whisper_url)
    generated = await client.post(
        "/api/v1/generate",
        json={"videoPaths": [str(video)], "language": "fr", "source": "embedded"},
    )
    assert generated.status_code == 200, generated.text
    job = await wait_status(generated.json()["jobs"][0]["id"], "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)

    async def stored() -> TrackVerdict:
        async with session_scope() as session:
            row = await session.get(ProbeResultRow, str(video))
        assert row is not None
        [verdict] = [TrackVerdict.model_validate(v) for v in row.verdicts["fr"]]
        return verdict

    final = await stored()
    assert final.accepted and final.bilingual and not final.provisional

    response = await client.get("/api/v1/probe", params={"videoPath": str(video), "language": "fr"})
    assert response.status_code == 200, response.text
    body = response.json()
    [preview] = body["verdicts"]
    flags = (preview["accepted"], preview["bilingual"], preview["provisional"])
    assert flags == (True, True, True), preview["reasons"]
    assert [r["code"] for r in preview["reasons"]] == ["bilingual_split"]
    plan = body["plan"]
    used = [c["ref"] for c in (plan["primary"], plan["reference"]) if c and c["ref"]]
    assert {"origin": "embedded", "streamIndex": 2}.items() <= used[0].items()
    assert await stored() == final  # the preview's provisional verdict did not replace it

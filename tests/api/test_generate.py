"""``POST /api/v1/generate`` (PR-10 acceptance 8), plus the PR-10 additions to other areas: the
transcription and translation settings testers and ``transcriptionLeavesLocalNetwork``."""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.jobs import BlocklistEntry, Job
from parlarr.db.session import session_scope
from parlarr.jobs import registry
from parlarr.jobs.payloads import JobType
from parlarr.transcribe import remote
from tests.mocks.llm_responder import LlmMockServer
from tests.mocks.whisper import WhisperMock
from tests.plugins.app import SetupDone, make_client
from tests.plugins.integrations import register_output
from tests.plugins.jobs import put_settings
from tests.plugins.llm import ANTHROPIC_KEY

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    registry._handlers.pop(JobType.GENERATE, None)  # queued jobs wait; nothing runs
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def media(tmp_path: Path, client: httpx2.AsyncClient) -> Path:
    root = tmp_path / "media"
    (root / "Show").mkdir(parents=True)
    for name in ("Episode One.mkv", "Episode Two.mkv"):
        (root / "Show" / name).write_bytes(b"video")
    await put_settings("media_management", libraryRoots=[str(root)])
    return root


async def jobs() -> list[Job]:
    async with session_scope() as session:
        return list(await session.scalars(sa.select(Job).order_by(Job.id)))


async def test_generate_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.post("/api/v1/generate", json={"videoPaths": ["/x.mkv"]})
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_path_outside_the_roots_is_forbidden(
    client: httpx2.AsyncClient, media: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere.mkv"
    outside.write_bytes(b"video")
    inside = media / "Show" / "Episode One.mkv"
    for paths in (
        [str(outside)],
        [str(inside), str(outside)],
        [f"{media}/Show/../../elsewhere.mkv"],
    ):
        response = await client.post("/api/v1/generate", json={"videoPaths": paths})
        assert (response.status_code, response.json()["code"]) == (403, "path_not_allowed")
        assert str(outside) not in response.text
    assert await jobs() == []


async def test_no_roots_rejects_every_path(client: httpx2.AsyncClient, tmp_path: Path) -> None:
    video = tmp_path / "v.mkv"
    video.write_bytes(b"video")
    response = await client.post("/api/v1/generate", json={"videoPaths": [str(video)]})
    assert response.status_code == 403


async def test_generate_queues_jobs(client: httpx2.AsyncClient, media: Path) -> None:
    one, two = media / "Show" / "Episode One.mkv", media / "Show" / "Episode Two.mkv"
    response = await client.post(
        "/api/v1/generate",
        json={
            "videoPaths": [str(one), str(two), str(media / "Show" / "Gone.mkv")],
            "language": "French",
            "layout": "both",
            "source": "sidecar",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [j["created"] for j in body["jobs"]] == [True, True]
    assert body["skipped"] == [
        {"videoPath": str(media / "Show" / "Gone.mkv"), "reason": "the file does not exist"}
    ]
    queued = await jobs()
    assert [(j.video_path, j.language, j.priority, j.requested_by) for j in queued] == [
        (str(one), "fr", 0, "api"),
        (str(two), "fr", 0, "api"),
    ]
    assert queued[0].payload["layout"] == "both" and queued[0].payload["source"] == "sidecar"
    again = await client.post("/api/v1/generate", json={"videoPaths": [str(one)], "language": "fr"})
    assert again.json()["jobs"] == [{"id": queued[0].id, "created": False, "status": "queued"}]


async def test_files_whose_outputs_cannot_be_written_are_skipped(
    client: httpx2.AsyncClient, media: Path
) -> None:
    """Issue #121: the output pre-flight also runs before a job is queued. A user file at the
    target, or Parlarr's own file without regenerate under overwrite "never", is reported in
    ``skipped``; without a language the job's own pre-flight (in ``select``) checks it."""
    one, two = media / "Show" / "Episode One.mkv", media / "Show" / "Episode Two.mkv"
    user = one.with_name("Episode One.fr.learn.ass")
    user.write_bytes(b"the user's own subtitle")
    await register_output(two, ".fr.learn.ass", b"Parlarr's output")
    body = {"videoPaths": [str(one), str(two)], "language": "fr"}
    response = await client.post("/api/v1/generate", json=body)
    assert response.status_code == 200, response.text
    skipped = {s["videoPath"]: s["reason"] for s in response.json()["skipped"]}
    assert "was not written by Parlarr" in skipped[str(one)]
    assert "regenerate or allow replacing own files" in skipped[str(two)]
    assert response.json()["jobs"] == [] and await jobs() == []
    regenerate = await client.post("/api/v1/generate", json=body | {"regenerate": True})
    assert [s["videoPath"] for s in regenerate.json()["skipped"]] == [str(one)]
    assert [j.video_path for j in await jobs()] == [str(two)]
    unknown = await client.post("/api/v1/generate", json={"videoPaths": [str(one)]})
    assert unknown.json()["skipped"] == [] and len(unknown.json()["jobs"]) == 1
    assert user.read_bytes() == b"the user's own subtitle"


async def test_single_item_is_high_priority_and_blocklist_does_not_block(
    client: httpx2.AsyncClient, media: Path
) -> None:
    video = media / "Show" / "Episode One.mkv"
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=str(video), language=None, reason="test"))
    response = await client.post("/api/v1/generate", json={"videoPaths": [str(video)]})
    assert response.status_code == 200
    [job] = await jobs()
    assert (job.priority, job.language) == (10, None)
    assert (job.payload["title_kind"], job.payload["title_id"]) == (None, None)  # not in library


async def test_change_source_job_carries_the_title(client: httpx2.AsyncClient, media: Path) -> None:
    """Title detail's "Change source" posts the file: its job names the owning title (#134)."""
    from tests.api.test_render import add_movie

    video = media / "Show" / "Episode Two.mkv"
    movie_id = await add_movie(video)
    response = await client.post(
        "/api/v1/generate",
        json={"videoPaths": [str(video)], "source": "embedded", "language": "fr"},
    )
    assert response.status_code == 200, response.text
    [job] = await jobs()
    assert (job.payload["title_kind"], job.payload["title_id"]) == ("movie", movie_id)
    assert job.title == "Invented Film (2021) (fr)"


@pytest.mark.parametrize(
    "body",
    [{"videoPaths": []}, {"videoPaths": ["/a.mkv"], "language": "Klingon"},
     {"videoPaths": ["/a.mkv"], "layout": "diagonal"}, {"videoPaths": [""]},
     {"videoPaths": ["/" + "a" * 4096]}, {"videoPaths": ["/a.mkv"] * 501}],
)  # fmt: skip
async def test_invalid_request_is_422(client: httpx2.AsyncClient, body: dict[str, object]) -> None:
    response = await client.post("/api/v1/generate", json=body)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


# --- settings testers and system status (PR-10 edits of PR-03 areas) ---


async def test_transcription_tester(
    client: httpx2.AsyncClient, whisper_mock: WhisperMock, whisper_url: str
) -> None:
    off = await client.post("/api/v1/settings/transcription/test", json={"backend": "none"})
    assert off.status_code == 200 and off.json()["ok"] is False
    on = await client.post(
        "/api/v1/settings/transcription/test",
        json={"backend": "remote", "remote": {"baseUrl": whisper_url}},
    )
    assert on.status_code == 200, on.text
    assert on.json()["ok"] is True
    assert on.json()["details"]["audioLeavesLocalNetwork"] is False  # loopback


async def test_transcription_test_flags_audio_leaving_under_the_contract_key(
    client: httpx2.AsyncClient,
    whisper_mock: WhisperMock,
    whisper_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #133: the Test result carries ``details.audioLeavesLocalNetwork`` (02-contracts.md
    section 10), the key the Settings tab and the setup wizard read for the privacy notice and
    label in the Test result; the old ``leavesLocalNetwork`` made the notice never appear."""

    async def outside(root: str) -> bool:
        return True

    monkeypatch.setattr(remote, "leaves_local_network", outside)
    response = await client.post(
        "/api/v1/settings/transcription/test",
        json={"backend": "remote", "remote": {"baseUrl": whisper_url}},
    )
    details = response.json()["details"]
    assert details["audioLeavesLocalNetwork"] is True
    assert "leavesLocalNetwork" not in details
    frontend = Path(__file__).parents[2] / "frontend" / "src"
    notice = (frontend / "features" / "settings" / "tabs" / "transcription.tsx").read_text()
    assert "details?.audioLeavesLocalNetwork === true" in notice
    labels = json.loads((frontend / "i18n" / "en" / "settings.json").read_text())
    assert "audioLeavesLocalNetwork" in labels["test"]["details"]


async def test_translation_tester(
    client: httpx2.AsyncClient, anthropic_mock: LlmMockServer, anthropic_url: str
) -> None:
    body = {
        "anthropic": {"apiKey": ANTHROPIC_KEY, "baseUrl": anthropic_url},
        "models": {"translation": {"provider": "anthropic", "model": "claude-test-model"}},
    }
    response = await client.post("/api/v1/settings/translation/test", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    body["anthropic"]["apiKey"] = "sk-wrong"
    wrong = await client.post("/api/v1/settings/translation/test", json=body)
    assert wrong.json()["ok"] is False
    assert "sk-wrong" not in wrong.text


async def test_system_status_reports_where_audio_goes(
    client: httpx2.AsyncClient, whisper_url: str
) -> None:
    status = await client.get("/api/v1/system/status")
    assert status.json()["transcriptionLeavesLocalNetwork"] is None  # no server configured
    await put_settings("transcription", backend="remote", remote={"baseUrl": whisper_url})
    status = await client.get("/api/v1/system/status")
    assert status.json()["transcriptionLeavesLocalNetwork"] is False
    await put_settings("transcription", backend="remote", remote={"baseUrl": "http://8.8.8.8:9000"})
    status = await client.get("/api/v1/system/status")
    assert status.json()["transcriptionLeavesLocalNetwork"] is True
    await put_settings("transcription", backend="local")
    status = await client.get("/api/v1/system/status")
    assert status.json()["transcriptionLeavesLocalNetwork"] is False


async def test_system_status_reports_a_local_translation_server(
    client: httpx2.AsyncClient, fake_dns: Callable[[dict[str, list[str]]], None]
) -> None:
    """Issue #10: Settings notes that models on a server in the local network cost nothing."""
    # localhost: the PostgreSQL test database is reached by that name.
    fake_dns(
        {"ollama": ["172.18.0.3"], "llm.invented.example": ["8.8.8.8"], "localhost": ["127.0.0.1"]}
    )

    async def local(base_url: str) -> bool:
        await put_settings("translation", openaiCompatible={"baseUrl": base_url})
        return bool((await client.get("/api/v1/system/status")).json()["translationServerLocal"])

    assert not await local("")
    assert await local("http://ollama:11434/v1")
    assert await local("http://[fd00::5]:1234/v1")
    assert not await local("https://llm.invented.example/v1")

"""Resumability (docs/design/04-testing.md section 11, R2 to R8; lesson 7; PR-10 acceptance 3,
4 and 9). Batches hold 5 cues (28 cues -> 6 batches); final outputs are compared byte for byte
with an uninterrupted run of the same job."""

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.db.models.jobs import JobStage
from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.context import work_dir_of
from parlarr.jobs.payloads import GeneratePayload, RequestedBy
from parlarr.pipeline.context import WorkDir
from parlarr.translate.batch import BatchRequest, BatchResult, LlmTranslator
from tests.mocks import llm_anthropic, whisper
from tests.mocks.llm_responder import LlmMockServer, request_cues
from tests.mocks.server import serve
from tests.plugins.app import PASSWORD, running_app
from tests.plugins.jobs import put_settings, wait_status
from tests.plugins.llm import ANTHROPIC_KEY, TEST_PRICES
from tests.plugins.pipeline import CrashSnapshot, Pipeline, configure
from tests.plugins.synth import SynthFactory

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]


def output_of(video: Path) -> Path:
    return video.with_name(f"{video.stem}.fr.learn.ass")


@contextlib.contextmanager
def hold_translation(
    monkeypatch: pytest.MonkeyPatch, at_cue: int
) -> Iterator[tuple[asyncio.Event, asyncio.Event]]:
    """Hold the translate batch that contains ``at_cue`` before its request is sent. The held
    call keeps checking in, so a shutdown can stop it."""
    reached, release = asyncio.Event(), asyncio.Event()
    original = LlmTranslator.translate_batch

    async def held(self: LlmTranslator, request: BatchRequest, *, checkpoint: Any) -> BatchResult:
        if any(c.i == at_cue for c in request.cues):
            reached.set()
            while not release.is_set():
                await checkpoint()
                await asyncio.sleep(0.01)
        return await original(self, request, checkpoint=checkpoint)

    monkeypatch.setattr(LlmTranslator, "translate_batch", held)
    yield reached, release


async def wait_event(event: asyncio.Event, timeout: float = 30) -> None:
    await asyncio.wait_for(event.wait(), timeout)


async def stage_finish_times(job_id: int) -> dict[str, Any]:
    async with session_scope() as session:
        rows = await session.scalars(sa.select(JobStage).where(JobStage.job_id == job_id))
        return {row.stage: row.finished_at for row in rows if row.status == "completed"}


@pytest.fixture
def sqlite_url(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """R2 copies the database file with sqlite3's backup API, so it runs on SQLite only."""
    url = f"sqlite+aiosqlite:///{config_dir}/parlarr.db"
    monkeypatch.setenv("PARLARR_DATABASE_URL", url)
    return url


async def test_lesson7_completed_batches_are_not_requested_again_after_a_crash(
    sqlite_url: str,
    tmp_path: Path,
    anthropic_mock: LlmMockServer,
    translation_settings: Any,
    synth_media_factory: SynthFactory,
    crash_snapshot: Callable[[int], Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R2: hold the 3rd translate batch, copy the database and the work dir, stop the app,
    restore the copies and start a fresh app; the job resumes at the held batch."""
    media = synth_media_factory()
    with hold_translation(monkeypatch, at_cue=10) as (reached, release):
        async with running_app():
            await configure([str(tmp_path)], translation_settings, None)
            ref = await queue.enqueue_generate(
                GeneratePayload(video_path=str(media.video), language="fr"),
                title="crash",
                requested_by=RequestedBy.API,
            )
            assert ref is not None
            await wait_event(reached)
            before = await stage_finish_times(ref.id)
            snap: CrashSnapshot = await crash_snapshot(ref.id)
        release.set()
        snap.restore()
        first_run = [
            cue["i"]
            for call in anthropic_mock.calls_to("POST", "/v1/messages")
            for cue in request_cues(llm_anthropic._text(call.json()["messages"][-1]["content"]))
        ]
        async with running_app():  # lifespan: recover() requeues the running job
            job = await wait_status(ref.id, "completed", "failed", timeout=60)
            assert job.status == "completed", (job.error_code, job.error_message)
            after = await stage_finish_times(ref.id)
            sent = [
                cue["i"]
                for call in anthropic_mock.calls_to("POST", "/v1/messages")
                for cue in request_cues(llm_anthropic._text(call.json()["messages"][-1]["content"]))
            ]
            assert first_run == list(range(10))
            assert sorted(sent) == list(range(28))  # every cue once across both runs
            for stage in ("probe", "select", "acquire", "segment", "clean"):
                assert after[stage] == before[stage], stage  # completed stages kept
            reference = synth_media_factory()
            again = await queue.enqueue_generate(
                GeneratePayload(video_path=str(reference.video), language="fr"),
                title="reference",
                requested_by=RequestedBy.API,
            )
            assert again is not None
            assert (await wait_status(again.id, "completed", "failed", timeout=60)).status == (
                "completed"
            )
            async with session_scope() as session:
                rows = list(
                    await session.scalars(
                        sa.select(GeneratedFile).where(GeneratedFile.job_id == ref.id)
                    )
                )
    output = output_of(media.video)
    assert output.read_bytes() == output_of(reference.video).read_bytes()
    assert [r.path for r in rows] == [str(output)]
    assert rows[0].sha256 == hashlib.sha256(output.read_bytes()).hexdigest()
    assert not list(media.video.parent.glob(".*.parlarr-tmp"))
    assert not work_dir_of(ref.id).exists()


async def test_damaged_artefacts_are_redone(
    pipeline: Pipeline,
    reference_output: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R5: a missing batch file is re-requested alone; a corrupt transcript re-runs transcribe
    and every later stage; a missing work dir re-runs everything."""
    expected = await reference_output("audio_only")
    media = pipeline.media("audio_only")
    with hold_translation(monkeypatch, at_cue=15) as (reached, release):
        ref = await queue.enqueue_generate(
            GeneratePayload(video_path=str(media.video), language="fr"),
            title="damage",
            requested_by=RequestedBy.API,
        )
        assert ref is not None
        await wait_event(reached)
        await pipeline.runner.restart(grace=1.0)  # the job checks in and goes back to the queue
        work = work_dir_of(ref.id)
        (work / "translate/batch_001.json").unlink()
        pipeline.anthropic.reset()
        release.set()
        job = await wait_status(ref.id, "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    resent = sorted(pipeline.translated_cues())
    assert resent[:5] == [5, 6, 7, 8, 9]  # batch 1 again, then the batches never finished
    assert 0 not in resent
    assert output_of(media.video).read_bytes() == expected

    # A corrupt transcript and a missing work dir, on a failed job that is retried.
    for damage in ("transcript", "work_dir"):
        other = pipeline.media("audio_only")
        await pipeline.configure(translation={"models": {"translation": {
            "provider": "anthropic", "model": "claude-missing-model"}}})  # fmt: skip
        failed = await pipeline.generate(other.video, language="fr")
        assert failed.status in ("failed", "paused"), failed.status
        work = work_dir_of(failed.id)
        if damage == "transcript":
            (work / "transcript.json").write_text("{broken")
        else:
            shutil.rmtree(work)
        await pipeline.configure()
        pipeline.whisper.reset()
        pipeline.anthropic.reset()
        if failed.status == "paused":
            await queue.resume(failed.id, override_budget=True)
        else:
            await queue.retry(failed.id)
        done = await wait_status(failed.id, "completed", "failed", timeout=60)
        assert done.status == "completed", (damage, done.error_code, done.error_message)
        chunk_requests = len(pipeline.whisper.calls_to("POST", "/v1/audio/transcriptions"))
        assert chunk_requests == (1 if damage == "work_dir" else 0)
        assert output_of(other.video).read_bytes() == expected


async def test_retry_resumes_or_starts_from_scratch(pipeline: Pipeline) -> None:
    """R6: a failed job retried resumes after its completed batches; fromScratch deletes the
    work dir, stage and batch rows and the snapshot and runs everything again."""
    for from_scratch in (False, True):
        media = pipeline.media()
        pipeline.anthropic.reset()
        pipeline.anthropic.always_invalid = {12}  # batch 2 can never be translated
        failed = await pipeline.generate(media.video, language="fr")
        assert (failed.status, failed.error_code) == ("failed", "validation_failed")
        assert work_dir_of(failed.id).exists()  # kept for the retry
        pipeline.anthropic.reset()
        await queue.retry(failed.id, from_scratch=from_scratch)
        job = await wait_status(failed.id, "completed", "failed", timeout=60)
        assert job.status == "completed", (job.error_code, job.error_message)
        sent = pipeline.translated_cues()
        assert sent[0] == (0 if from_scratch else 10), from_scratch
        assert sorted(sent) == (list(range(28)) if from_scratch else list(range(10, 28)))


async def test_budget_cap_pauses_before_the_next_batch_and_resume_continues(
    pipeline: Pipeline, event_log: type, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R7, acceptance 9: a cap reached after the first batch pauses the job before batch 2;
    resuming with overrideBudget continues at batch 2."""
    log = event_log(events.EventType.BUDGET_CAP_REACHED)
    original = LlmTranslator.translate_batch
    calls = 0

    async def then_cap(self: LlmTranslator, request: BatchRequest, *, checkpoint: Any) -> Any:
        nonlocal calls
        result = await original(self, request, checkpoint=checkpoint)
        calls += 1
        if calls == 1:
            await put_settings("budgets", jobLimitUsd=0.000001)
        return result

    monkeypatch.setattr(LlmTranslator, "translate_batch", then_cap)
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr")
    assert (job.status, job.pause_reason) == ("paused", "budget_job")
    assert pipeline.translated_cues() == list(range(5))
    assert log.of(events.EventType.BUDGET_CAP_REACHED)[0]["scope"] == "job"
    pipeline.anthropic.reset()
    await queue.resume(job.id, override_budget=True)
    done = await wait_status(job.id, "completed", "failed", timeout=60)
    assert done.status == "completed", (done.error_code, done.error_message)
    assert pipeline.translated_cues() == list(range(5, 28))


async def test_lesson7_work_dirs_isolated_per_job(
    pipeline: Pipeline,
    reference_output: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R8, acceptance 4: two jobs on two copies run at the same time and each writes only in
    its own work dir; a failed job keeps its dir, completed ones remove theirs."""
    expected = await reference_output()
    writes: list[tuple[Path, Path]] = []
    original = WorkDir.path

    def recording(self: WorkDir, name: str) -> Path:
        path = original(self, name)
        writes.append((self.root, path))
        return path

    monkeypatch.setattr(WorkDir, "path", recording)
    pipeline.anthropic.latency_s = 0.02  # the two jobs overlap
    first, second = pipeline.media(), pipeline.media()
    refs = []
    for media in (first, second):
        ref = await queue.enqueue_generate(
            GeneratePayload(video_path=str(media.video), language="fr"),
            title=media.video.parent.name,
            requested_by=RequestedBy.API,
        )
        assert ref is not None
        refs.append(ref.id)
    running = await asyncio.gather(*(wait_status(i, "running") for i in refs))
    assert len(running) == 2
    jobs = [await wait_status(i, "completed", "failed", timeout=60) for i in refs]
    assert [j.status for j in jobs] == ["completed", "completed"]
    roots = {work_dir_of(i) for i in refs}
    assert {root for root, _ in writes} == roots
    for root, path in writes:
        assert path.resolve().is_relative_to(root.resolve())
    assert output_of(first.video).read_bytes() == expected
    assert output_of(second.video).read_bytes() == expected
    assert not any(root.exists() for root in roots)  # completed: removed
    failed = await pipeline.generate(pipeline.media().video, language="fr", source="ocr")
    assert (failed.status, failed.error_code) == ("failed", "source_unavailable")
    assert work_dir_of(failed.id).is_dir()  # failed: kept for debugging and retry


# --- R3 and R4: a real server process ---


def free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


class Server:
    def __init__(self, config: Path) -> None:
        self.config = config
        self.process: subprocess.Popen[str] | None = None
        self.url = ""

    def start(self) -> None:
        port = free_port()
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PARLARR_CONFIG_DIR": str(self.config),
            "PARLARR_LOG_LEVEL": "warning",
        }
        command = [sys.executable, "-m", "parlarr", "serve", "--host", "127.0.0.1"]
        self.process = subprocess.Popen(
            [*command, "--port", str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            text=True,
        )
        self.url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30
        while True:
            try:
                httpx2.get(f"{self.url}/ping", timeout=1)
                return
            except httpx2.TransportError:
                if time.monotonic() > deadline or self.process.poll() is not None:
                    raise
                time.sleep(0.1)

    def stop(self, sig: int) -> float:
        assert self.process is not None
        started = time.monotonic()
        self.process.send_signal(sig)
        self.process.wait(timeout=15)
        return time.monotonic() - started

    def kill(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)


def rows(config: Path, query: str, *args: Any) -> list[tuple[Any, ...]]:
    with contextlib.closing(sqlite3.connect(config / "parlarr.db")) as db:
        return db.execute(query, args).fetchall()


def poll(fn: Callable[[], Any], timeout: float) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = fn()
        if value:
            return value
        if time.monotonic() > deadline:
            raise TimeoutError("condition not reached")
        time.sleep(0.1)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    instance = Server(tmp_path / "config")
    try:
        yield instance
    finally:
        instance.kill()


@pytest.mark.slow
@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM], ids=["kill", "term"])
def test_lesson7_resume_after_kill(
    sig: int,
    server: Server,
    tmp_path: Path,
    anthropic_mock: LlmMockServer,
    anthropic_url: str,
    synth_media_factory: SynthFactory,
) -> None:
    """R3 (SIGKILL) and R4 (SIGTERM): kill the server mid-translate and start it again; the job
    resumes at the first incomplete batch, keeps its attempt, and the whisper mock heard each
    chunk once."""
    media = synth_media_factory("audio_only")
    whisper_mock = whisper.create_app()
    anthropic_mock.latency_s = 0.2
    with serve(whisper_mock) as whisper_url, contextlib.ExitStack() as stack:
        server.start()
        client = stack.enter_context(httpx2.Client(base_url=server.url, timeout=10))
        response = client.post(
            "/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
        )
        assert response.status_code == 204, response.text
        key = client.get("/initialize.json").json()["apiKey"]
        client.headers["X-Api-Key"] = key
        settings = {
            "languages": {"nativeLanguage": "en", "learningLanguages": [{"code": "fr"}]},
            "mediaManagement": {"libraryRoots": [str(media.video.parent)]},
            "transcription": {"backend": "remote", "remote": {"baseUrl": whisper_url}},
            "translation": {
                "anthropic": {"apiKey": ANTHROPIC_KEY, "baseUrl": anthropic_url},
                "models": {"translation": {"provider": "anthropic", "model": "claude-test-model"}},
                "batchSize": 5,
                "concurrency": 1,
                "priceTable": TEST_PRICES,
            },
        }
        for section, body in settings.items():
            name = {"mediaManagement": "media_management"}.get(section, section)
            assert client.put(f"/api/v1/settings/{name}", json=body).status_code == 200
        created = client.post(
            "/api/v1/generate", json={"videoPaths": [str(media.video)], "language": "fr"}
        )
        assert created.status_code == 200, created.text
        job_id = created.json()["jobs"][0]["id"]

        def two_batches() -> bool:
            detail = client.get(f"/api/v1/jobs/{job_id}").json()
            return detail["batches"].get("translate", {}).get("completed", 0) >= 2

        poll(two_batches, 60)
        elapsed = server.stop(sig)
        done_before = rows(
            server.config,
            "SELECT first_item, last_item FROM job_batches WHERE job_id = ? AND stage = "
            "'translate' AND status = 'completed'",
            job_id,
        )
        status, attempt = rows(server.config, "SELECT status, attempt FROM jobs WHERE id = ?",
                               job_id)[0]  # fmt: skip
        if sig == signal.SIGTERM:
            assert elapsed < 8
            assert status == "queued"  # graceful: back in the queue, state intact
        assert len(done_before) >= 2
        sent_before = len(anthropic_mock.calls_to("POST", "/v1/messages"))

        server.start()
        client.base_url = httpx2.URL(server.url)  # a new port
        poll(
            lambda: (
                rows(server.config, "SELECT status FROM jobs WHERE id = ?", job_id)[0][0]
                == "completed"
            ),
            60,
        )
        job = client.get(f"/api/v1/jobs/{job_id}").json()
    anthropic_mock.latency_s = 0
    assert job["attempt"] == attempt == 0
    assert len(whisper_mock.calls_to("POST", "/v1/audio/transcriptions")) == 1
    finished = {
        i for first, last in done_before for i in range(first, last + 1)
    }  # positions of the completed batches
    after = anthropic_mock.calls_to("POST", "/v1/messages")[sent_before:]
    resent = {
        cue["i"]
        for call in after
        for cue in request_cues(llm_anthropic._text(call.json()["messages"][-1]["content"]))
    }
    assert not resent & finished  # completed batches were not requested again
    output = output_of(media.video)
    assert output.is_file()
    assert not list(media.video.parent.glob(".*.parlarr-tmp"))
    assert not (server.config / "work" / str(job_id)).exists()
    [(sha,)] = rows(server.config, "SELECT sha256 FROM generated_files WHERE job_id = ?", job_id)
    assert sha == hashlib.sha256(output.read_bytes()).hexdigest()
    json.dumps(job)

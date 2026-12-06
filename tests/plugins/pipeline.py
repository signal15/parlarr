"""Pipeline fixtures (docs/design/04-testing.md sections 5.2 and 11, owner PR-10).

``pipeline`` configures the test database for generation (French learner, English native, the
Anthropic and whisper mocks, batches of 5 cues) and runs the worker lanes; its ``generate``
enqueues a job and waits for it. ``reference_output`` is the bytes of an uninterrupted run,
computed once per session. ``crash_snapshot`` copies the database and a job's work dir while a
stage is held, so a test can restore them into a fresh app (R2).
"""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from parlarr.core.config import load_bootstrap
from parlarr.db.models.jobs import Job
from parlarr.jobs import queue
from parlarr.jobs.context import work_dir_of
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy
from parlarr.pipeline import jobs as pipeline_jobs
from parlarr.settings import secrets
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.service import get_service
from tests.mocks import llm_anthropic
from tests.mocks.llm_responder import LlmMockServer, request_cues
from tests.mocks.whisper import WhisperMock
from tests.plugins.jobs import JobRunner, wait_status
from tests.synth.media import SynthMedia

SynthFactory = Callable[..., SynthMedia]

BATCH_SIZE = 5  # 28 cues -> 6 batches (the setting's minimum is 5)
FINAL = ("completed", "failed", "paused", "cancelled")


async def configure(
    roots: list[str],
    llm: TranslationSettings,
    whisper_url: str | None,
    **sections: dict[str, Any],
) -> None:
    """Settings for generation tests; ``sections`` overrides fields of sections by name."""
    service = get_service()
    data: dict[str, dict[str, Any]] = {
        "languages": {"native_language": "en", "learning_languages": [{"code": "fr"}]},
        "media_management": {"library_roots": roots},
        "translation": secrets.dump_with_secrets(llm)
        | {"batch_size": BATCH_SIZE, "concurrency": 1},
        "transcription": {"backend": "remote", "remote": {"base_url": whisper_url or ""}},
    }
    for name, values in sections.items():
        data[name] = data.get(name, {}) | values
    for name, values in data.items():
        current = secrets.dump_with_secrets(await service.get_by_name(name))
        await service.put(name, current | values)


@dataclass
class Pipeline:
    root: Path
    anthropic: LlmMockServer
    whisper: WhisperMock
    media: SynthFactory
    translation: TranslationSettings
    whisper_url: str
    runner: JobRunner

    async def configure(self, **sections: dict[str, Any]) -> None:
        await configure([str(self.root)], self.translation, self.whisper_url, **sections)

    async def generate(
        self,
        video: Path,
        *,
        requested_by: RequestedBy = RequestedBy.API,
        timeout: float = 60,
        wait_for: tuple[str, ...] = FINAL,
        **fields: Any,
    ) -> Job:
        """Enqueue a generate job and wait until it reaches one of ``wait_for``."""
        ref = await queue.enqueue(
            JobType.GENERATE,
            GeneratePayload(video_path=str(video), **fields),
            title=video.stem,
            requested_by=requested_by,
        )
        return await wait_status(ref.id, *wait_for, timeout=timeout)

    def translated_cues(self) -> list[int]:
        """Cue indices sent to the LLM mock, one entry per cue per request, in order."""
        return [
            cue["i"]
            for call in self.anthropic.calls_to("POST", "/v1/messages")
            for cue in request_cues(llm_anthropic._text(call.json()["messages"][-1]["content"]))
        ]


@pytest.fixture
async def pipeline(
    job_runner: JobRunner,
    tmp_path: Path,
    anthropic_mock: LlmMockServer,
    whisper_mock: WhisperMock,
    whisper_url: str,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
) -> Pipeline:
    pipeline_jobs.register()
    env = Pipeline(
        root=tmp_path,
        anthropic=anthropic_mock,
        whisper=whisper_mock,
        media=synth_media_factory,
        translation=translation_settings,
        whisper_url=whisper_url,
        runner=job_runner,
    )
    await env.configure()
    return env


_references: dict[tuple[Any, ...], bytes] = {}


@pytest.fixture
def reference_output(pipeline: Pipeline) -> Callable[..., Awaitable[bytes]]:
    """``await reference_output(variant="full", **payload)``: the ``.ass`` bytes of an
    uninterrupted run of the same job on a fresh copy of the media (cached for the session)."""

    async def get(variant: str = "full", **fields: Any) -> bytes:
        key = (variant, tuple(sorted(fields.items())))
        if key not in _references:
            media = pipeline.media(variant)
            job = await pipeline.generate(media.video, language="fr", **fields)
            assert job.status == "completed", (job.error_code, job.error_message)
            path = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
            _references[key] = path.read_bytes()
            pipeline.anthropic.reset()
            pipeline.whisper.reset()
        return _references[key]

    return get


@dataclass
class CrashSnapshot:
    """The database file and one job's work dir, copied while the job was held mid-stage."""

    job_id: int
    database: Path
    work_dir: Path
    copies: list[Path] = field(default_factory=list)

    def restore(self) -> None:
        """Put the copies back in place (the app must be stopped)."""
        live_db = Path(load_bootstrap().database_url.removeprefix("sqlite+aiosqlite:///"))
        for suffix in ("-wal", "-shm"):
            Path(f"{live_db}{suffix}").unlink(missing_ok=True)
        shutil.copyfile(self.database, live_db)
        target = work_dir_of(self.job_id)
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(self.work_dir, target)


@pytest.fixture
def crash_snapshot(tmp_path: Path) -> Callable[[int], Awaitable[CrashSnapshot]]:
    """``await crash_snapshot(job_id)``: copy the SQLite database with
    ``sqlite3.Connection.backup`` and the job's work dir with ``shutil.copytree``."""

    async def take(job_id: int) -> CrashSnapshot:
        out = tmp_path / f"crash-{job_id}"
        out.mkdir()
        live_db = load_bootstrap().database_url.removeprefix("sqlite+aiosqlite:///")

        def copy() -> CrashSnapshot:
            database = out / "parlarr.db"
            with sqlite3.connect(live_db) as source, sqlite3.connect(database) as target:
                source.backup(target)
            source.close()
            target.close()
            work = out / "work"
            shutil.copytree(work_dir_of(job_id), work)
            return CrashSnapshot(job_id, database, work)

        return await asyncio.to_thread(copy)

    return take

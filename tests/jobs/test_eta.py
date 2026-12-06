"""Queue ETA during long stages (issue #174, 01-architecture.md section 4.9): seeded from the
pre-run estimate, weighted per stage, counting down on the periodic refresh while one long
request reports no progress, and converging on the real remaining time."""

import asyncio
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core import events
from parlarr.db.session import session_scope
from parlarr.jobs import payloads, queue, registry, workers
from parlarr.jobs.context import JobContext, WorkerContext
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy, StageStatus, TaskPayload
from parlarr.library import estimates
from parlarr.library.estimates import estimate_item
from parlarr.pipeline import runner
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.sources import SourceKind
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.transcribe.remote import RemoteTranscriber
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import (
    Clock,
    EventLog,
    JobRunner,
    job_row,
    make_job,
    put_settings,
    wait_status,
    wait_until,
)
from tests.plugins.pipeline import configure
from tests.plugins.recommendations import Library, store_probe
from tests.plugins.synth import SynthFactory

pytestmark = pytest.mark.anyio

STAGES = ["transcribe", "translate"]


async def running_context(**fields: Any) -> WorkerContext:
    ctx = WorkerContext(await make_job("running", **fields))
    await ctx.init_stages(STAGES)
    return ctx


async def stored_eta(ctx: WorkerContext) -> int | None:
    return (await job_row(ctx.job_id)).eta_s


async def test_estimate_seeds_the_eta_and_a_held_stage_counts_it_down(
    job_db: None, clock: Clock
) -> None:
    """A stage that reports no progress (one long request) counts its estimate down on each
    refresh, never below the time of the stages after it and never below zero."""
    ctx = await running_context()
    ctx.set_estimate({"transcribe": 60.0, "translate": 30.0})
    assert ctx.eta_s == 90  # set before the first progress report
    await ctx.set_stage("transcribe", StageStatus.RUNNING)
    ctx.progress(stage="transcribe", stage_progress=0.0, overall=0.0)
    log = EventLog(events.EventType.JOB_PROGRESS)
    seen = []
    for step in (10, 25, 20, 40):
        clock.advance(step)
        await ctx.tick()
        seen.append(await stored_eta(ctx))
    assert seen == [80, 55, 35, 30]  # transcribe overran its 60 s: translate's 30 s remain
    assert [e["etaSeconds"] for e in log.of(events.EventType.JOB_PROGRESS)] == seen
    await ctx.tick()  # nothing changed: no write, no event
    assert len(log.of(events.EventType.JOB_PROGRESS)) == 4
    await ctx.set_stage("transcribe", StageStatus.COMPLETED)
    await ctx.set_stage("translate", StageStatus.RUNNING)
    assert await stored_eta(ctx) == 30
    clock.advance(45)
    await ctx.tick()
    assert await stored_eta(ctx) == 0  # never negative
    log.close()


async def test_eta_converges_on_the_real_remaining_time(job_db: None, clock: Clock) -> None:
    """The estimate says 100 s, the stage really takes 200 s: from 5 % of the stage on, its
    own rate projects the end, and the ETA counts down between reports."""
    ctx = await running_context()
    ctx.set_estimate({"transcribe": 100.0, "translate": 30.0})
    await ctx.set_stage("transcribe", StageStatus.RUNNING)
    clock.advance(8)
    ctx.progress(stage="transcribe", stage_progress=0.04, overall=0.02)  # under 5 %: estimate
    assert ctx.eta_s == 100 - 8 + 30
    clock.advance(12)
    for elapsed in range(20, 200, 20):  # a report every 20 s of the stage
        ctx.progress(stage="transcribe", stage_progress=elapsed / 200, overall=0.3)
        assert ctx.eta_s == 200 - elapsed + 30  # the real remaining time
        clock.advance(10)  # half-way to the next report, no progress
        await ctx.tick()
        assert ctx.eta_s == await stored_eta(ctx) == 200 - elapsed - 10 + 30
        clock.advance(10)


async def test_resumed_batches_do_not_count_as_this_runs_progress(
    job_db: None, clock: Clock
) -> None:
    """Two of four batches were done by the run before: half the estimate is left, and the
    first new batch, 10 s in, leaves one batch of 10 s (not 3 s, as if this run had done three
    batches in 10 s)."""
    first = await running_context()
    await first.set_stage("translate", StageStatus.RUNNING)
    batches = await first.plan_batches("translate", [(0, 4), (5, 9), (10, 14), (15, 19)])
    for batch in batches[:2]:
        await first.set_batch("translate", batch.batch_index, StageStatus.COMPLETED)
    resumed = WorkerContext(await job_row(first.job_id))  # the next run of the same job
    resumed.set_estimate({"translate": 40.0})
    await resumed.set_stage("translate", StageStatus.RUNNING)
    resumed.progress(stage="translate", stage_progress=0.0, overall=0.0)
    await resumed.plan_batches("translate", [])  # returns the stored plan
    clock.advance(4)
    await resumed.tick()
    assert resumed.eta_s == 40 // 2 - 4  # half the stage's estimate is left
    clock.advance(6)
    resumed.progress(stage="translate", stage_progress=0.75, overall=0.75)
    assert resumed.eta_s == 10


async def test_an_early_milestone_does_not_replace_the_stage_estimate(
    job_db: None, clock: Clock
) -> None:
    """Select reports 0.2 right after it starts, then waits on the Bazarr search with no
    progress: the ETA counts the seeded search wait down instead of freezing at the later
    stages' time (one report gives no rate). The runner's own 0.0 report at stage start
    (runner.py) is no anchor for a rate either."""
    ctx = WorkerContext(await make_job("running"))
    await ctx.init_stages(["select", "translate"])
    ctx.set_estimate({"select": 120.0, "translate": 30.0})
    await ctx.set_stage("select", StageStatus.RUNNING)
    ctx.progress(stage="select", stage_progress=0.0, overall=0.0)  # as runner.py does
    clock.advance(1)
    ctx.progress(stage="select", stage_progress=0.2, overall=0.02)
    assert ctx.eta_s == 120 - 1 + 30
    seen = []
    for _ in range(5):
        clock.advance(20)
        await ctx.tick()
        seen.append(await stored_eta(ctx))
    assert seen == [129, 109, 89, 69, 49]


async def test_parallel_batches_that_finish_together_give_the_real_rate(
    job_db: None, clock: Clock
) -> None:
    """Translate runs ten batches two at a time, 60 s per pair: the first two report within
    half a second of each other. The ETA keeps the estimate until then and afterwards
    projects the rate since the stage started (about 240 s left), counting down, instead of
    the near-zero rate between the two batches."""
    ctx = WorkerContext(await make_job("running"))
    await ctx.init_stages(["translate"])
    ctx.set_estimate({"translate": 300.0})
    await ctx.set_stage("translate", StageStatus.RUNNING)
    ctx.progress(stage="translate", stage_progress=0.0, overall=0.0)  # as runner.py does
    ctx.progress(stage="translate", stage_progress=0.0, overall=0.0)  # the stage's own start
    clock.advance(60)
    ctx.progress(stage="translate", stage_progress=0.1, overall=0.1)
    assert ctx.eta_s == 300 - 60  # one batch gives no rate
    clock.advance(0.5)
    ctx.progress(stage="translate", stage_progress=0.2, overall=0.2)
    seen = [ctx.eta_s]
    for _ in range(3):
        clock.advance(10)
        await ctx.tick()
        seen.append(await stored_eta(ctx))
    assert seen == [242, 232, 222, 212]  # 60.5 s for 20 %: 242 s for the other 80 %


async def test_without_an_estimate_the_rate_eta_counts_down_between_reports(
    job_db: None, clock: Clock
) -> None:
    ctx = await running_context()
    ctx.progress(stage="sync", stage_progress=0.04, overall=0.04)
    assert ctx.eta_s is None  # below 5 % and no estimate
    clock.advance(10)
    ctx.progress(stage="sync", stage_progress=0.5, overall=0.5)
    assert ctx.eta_s == 10
    clock.advance(4)
    await ctx.tick()
    assert await stored_eta(ctx) == 6
    clock.advance(20)
    await ctx.tick()
    assert await stored_eta(ctx) == 0  # never negative


async def test_worker_refreshes_the_eta_of_a_job_held_in_one_request(
    job_runner: JobRunner, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the worker lanes: a handler waits on one request without progress or
    checkpoints; the stored ETA still counts down, and the finished job has none."""
    monkeypatch.setattr(workers, "ETA_REFRESH_S", 0.02)
    release = asyncio.Event()

    async def handler(ctx: JobContext) -> None:
        await ctx.init_stages(STAGES)
        ctx.set_estimate({"transcribe": 60.0, "translate": 30.0})
        await ctx.set_stage("transcribe", StageStatus.RUNNING)
        await release.wait()

    registry.register(JobType.CLEANUP, handler)
    ref = await queue.enqueue(
        JobType.CLEANUP, TaskPayload(), title="Invented", requested_by=RequestedBy.SYSTEM
    )

    async def eta_is(value: int) -> bool:
        return (await job_row(ref.id)).eta_s == value

    await wait_until(lambda: eta_is(90))
    for step, expected in ((15, 75), (30, 45), (30, 30)):
        clock.advance(step)
        await wait_until(lambda value=expected: eta_is(value))
    release.set()
    job = await wait_status(ref.id, "completed")
    assert job.eta_s is None


async def test_a_failing_refresh_never_fails_the_job(
    job_runner: JobRunner, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The refresh logs a failed write (a locked database) and keeps going."""
    monkeypatch.setattr(workers, "ETA_REFRESH_S", 0.01)
    calls: list[int] = []

    async def broken(self: WorkerContext) -> None:
        calls.append(self.job_id)
        raise RuntimeError("database is locked")

    async def handler(ctx: JobContext) -> None:
        while len(calls) < 2:
            await asyncio.sleep(0.01)

    monkeypatch.setattr(WorkerContext, "tick", broken)
    registry.register(JobType.CLEANUP, handler)
    with caplog.at_level(logging.WARNING, logger=workers.__name__):
        ref = await queue.enqueue(
            JobType.CLEANUP, TaskPayload(), title="Invented", requested_by=RequestedBy.SYSTEM
        )
        assert (await wait_status(ref.id, "completed", "failed")).status == "completed"
    assert "ETA refresh failed" in caplog.text


async def test_seed_counts_only_stages_still_to_run_and_survives_a_failing_estimator(
    job_db: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ids = (StageId.PROBE, StageId.SELECT, StageId.TRANSCRIBE, StageId.TRANSLATE)
    ctx = WorkerContext(await make_job("running"))
    await ctx.init_stages(ids)
    await ctx.set_stage(StageId.TRANSCRIBE, StageStatus.COMPLETED)  # by an earlier run
    states = {s.stage: s for s in await ctx.stages()}
    stage_ctx = SimpleNamespace(job=ctx, payload=None, finished={StageId.PROBE})

    async def estimator(payload: Any) -> dict[str, float]:
        return {"select": 5.0, "transcribe": 60.0, "translate": 30.0}

    monkeypatch.setattr(runner, "_estimator", estimator)
    await runner._seed_eta(stage_ctx, ids, states)  # a stub StageContext
    assert ctx.eta_s == 35  # select and translate; probe ran, transcribe was done before

    async def failing(payload: Any) -> dict[str, float]:
        raise OSError("/media/Invented/film.mkv is unreadable")

    fresh = WorkerContext(await make_job("running", active_key="s" * 64))
    monkeypatch.setattr(runner, "_estimator", failing)
    with caplog.at_level(logging.WARNING, logger=runner.__name__):
        await runner._seed_eta(
            SimpleNamespace(job=fresh, payload=None, finished=set()), ids, states
        )
    assert fresh.eta_s is None  # the progress rate decides, from 5 % on
    assert "OSError" in caplog.text and "/media" not in caplog.text


async def test_estimate_splits_its_time_per_stage_and_follows_a_forced_source(
    library: Library,
) -> None:
    _, media = await library.movie("Invented Film")
    assert media
    await store_probe(Path(media.path), track="full", cue_count=1000, duration_ms=600_000)
    async with session_scope() as session:
        planned = await estimate_item(media.path, "fr", session)
    await put_settings("transcription", remote={"baseUrl": "http://whisper.invalid:8080"})
    async with session_scope() as session:  # default priority now plans Hybrid
        forced = await estimate_item(media.path, "fr", session, force_kind=SourceKind.WHISPER)
    assert planned.source_kind is SourceKind.EMBEDDED
    assert planned.stage_seconds == {"select": 0.0, "translate": 500.0}
    assert forced.source_kind is SourceKind.WHISPER
    transcribe = 600 * estimates.DEFAULT_TRANSCRIBE_FACTOR
    assert forced.stage_seconds["transcribe"] == pytest.approx(transcribe)
    for item in (planned, forced):
        assert item.duration_seconds == round(sum(item.stage_seconds.values()))
    assert "stageSeconds" not in planned.model_dump(by_alias=True)  # not part of the API


async def job_eta(client: httpx2.AsyncClient, app: FastAPI, job_id: int) -> Any:
    response = await client.get(f"{app.state.config.url_base}/api/v1/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()["etaSeconds"]


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_queue_eta_counts_down_during_a_remote_transcription(
    app: FastAPI,
    setup_done: SetupDone,
    tmp_path: Path,
    whisper_url: str,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit case: a Whisper job showed no ETA for the whole remote transcription. Now GET
    /api/v1/jobs/{id} has one from the pre-run estimate, and it shrinks while the single
    transcription request is held; the finished job has none."""
    offset = [0.0]
    monkeypatch.setattr(payloads, "monotonic", lambda: time.monotonic() + offset[0])
    monkeypatch.setattr(workers, "ETA_REFRESH_S", 0.02)
    reached, release = asyncio.Event(), asyncio.Event()
    original = RemoteTranscriber.transcribe

    async def held(self: RemoteTranscriber, audio: Any, **kwargs: Any) -> Any:
        reached.set()
        await release.wait()  # one long request: no progress, no checkpoint
        return await original(self, audio, **kwargs)

    monkeypatch.setattr(RemoteTranscriber, "transcribe", held)
    await configure([str(tmp_path)], translation_settings, whisper_url)
    media = synth_media_factory("audio_only")
    ref = await queue.enqueue_generate(
        GeneratePayload(video_path=str(media.video), language="fr"),
        title="Invented",
        requested_by=RequestedBy.API,
    )
    assert ref is not None
    await asyncio.wait_for(reached.wait(), 30)
    async with make_client(app, api_key=setup_done.api_key) as client:
        first = await job_eta(client, app, ref.id)
        assert isinstance(first, int) and first > 0
        # 60 s of audio at the default speed: 15 s of transcription, most of it still ahead.
        assert first >= 10
        seen = [first]
        for _ in range(2):
            offset[0] += 5

            async def lower() -> bool:
                return (await job_eta(client, app, ref.id)) <= seen[-1] - 4

            await wait_until(lower)
            seen.append(await job_eta(client, app, ref.id))
        assert seen == sorted(seen, reverse=True) and seen[-1] >= 0
        release.set()
        job = await wait_status(ref.id, "completed", "failed", timeout=60)
        assert job.status == "completed", (job.error_code, job.error_message)
        assert await job_eta(client, app, ref.id) is None

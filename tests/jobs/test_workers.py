"""Worker lanes, job execution, cancellation, retries, shutdown, crash recovery, resource
limits and the job context (PR-09 acceptance 1 to 4 and 7, spec lesson 7)."""

import asyncio
import json
from datetime import timedelta

import anyio
import pytest

from parlarr.core import events
from parlarr.core.errors import ParlarrError, UpstreamError
from parlarr.db.models.jobs import Job, JobBatch, JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import context, queue, registry, resources, workers
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import (
    GeneratePayload,
    JobType,
    Lane,
    ProbePayload,
    RequestedBy,
    Resource,
    StageStatus,
    TaskPayload,
)
from parlarr.settings.sections.jobs import JobsSettings
from parlarr.settings.service import get_service
from tests.plugins.jobs import (
    Clock,
    EventLog,
    Gate,
    JobRunner,
    job_row,
    put_settings,
    wait_status,
    wait_until,
)

pytestmark = pytest.mark.anyio


async def generate(n: int) -> queue.JobRef:
    payload = GeneratePayload(video_path=f"/media/movies/Invented Film {n}.mkv", language="fr")
    ref = await queue.enqueue_generate(
        payload, title=f"Invented Film {n}", requested_by=RequestedBy.UI
    )
    assert ref is not None
    return ref


async def probe(n: int) -> queue.JobRef:
    payload = ProbePayload(video_path=f"/media/movies/Probe {n}.mkv")
    return await queue.enqueue(
        JobType.PROBE, payload, title=f"Probe {n}", requested_by=RequestedBy.SYSTEM
    )


async def cleanup_job() -> queue.JobRef:
    return await queue.enqueue(
        JobType.CLEANUP, TaskPayload(), title="Cleanup", requested_by=RequestedBy.SYSTEM
    )


async def test_two_media_workers_third_waits_and_probes_do_not_delay_generate(
    job_runner: JobRunner,
) -> None:
    """Acceptance 1."""
    media, probes = Gate(), Gate()
    registry.register(JobType.GENERATE, media)
    registry.register(JobType.PROBE, probes)
    flood = [await probe(n) for n in range(30)]
    jobs = [await generate(n) for n in range(3)]
    await wait_until(lambda: _started(media, 2))
    await wait_until(lambda: _started(probes, 2))
    assert media.started == [jobs[0].id, jobs[1].id]  # claimed despite 30 queued probes
    assert (await job_row(jobs[2].id)).status == "queued"
    assert (await job_row(flood[2].id)).status == "queued"
    media.contexts[0].cancel_requested = True  # first job stops; the third takes its slot
    await wait_status(jobs[0].id, "cancelled")
    await wait_until(lambda: _started(media, 3))
    assert media.started[2] == jobs[2].id
    media.release.set()
    probes.release.set()
    for ref in jobs[1:]:
        await wait_status(ref.id, "completed")


async def _started(gate: Gate, count: int) -> bool:
    return len(gate.started) >= count


async def test_raising_max_concurrent_jobs_starts_another_job(job_runner: JobRunner) -> None:
    media = Gate()
    registry.register(JobType.GENERATE, media)
    jobs = [await generate(n) for n in range(3)]
    await wait_until(lambda: _started(media, 2))
    await put_settings("jobs", maxConcurrentJobs=3)
    await wait_until(lambda: _started(media, 3))
    media.release.set()
    await wait_status(jobs[2].id, "completed")


async def test_handler_result_completes_job_and_removes_work_dir(job_runner: JobRunner) -> None:
    async def handler(ctx: JobContext) -> TaskPayload:
        (ctx.work_dir / "artefact.json").write_text("{}")
        ctx.warn("invented_warning", "Something to know", stage="cleanup")
        return TaskPayload(manual=True)

    registry.register(JobType.CLEANUP, handler)
    log = EventLog(events.EventType.JOB_COMPLETED)
    ref = await cleanup_job()
    job = await wait_status(ref.id, "completed")
    assert job.result == {"manual": True} and job.progress == 1.0 and job.active_key is None
    assert job.warnings == [
        {"code": "invented_warning", "message": "Something to know", "stage": "cleanup"}
    ]
    assert not context.work_dir_of(ref.id).exists()
    await log.wait(events.EventType.JOB_COMPLETED)
    log.close()


async def test_cancel_running_job_is_acknowledged_at_the_next_checkpoint(
    job_runner: JobRunner,
) -> None:
    """Acceptance 3, first half."""
    gate = Gate(checkpoints=True)
    registry.register(JobType.CLEANUP, gate)
    ref = await cleanup_job()
    await wait_until(lambda: _started(gate, 1))
    gate.contexts[0].work_dir  # noqa: B018  # create the work dir
    summary = await queue.cancel(ref.id)
    assert summary.status == "running"
    job = await wait_status(ref.id, "cancelled")
    assert job.finished_at is not None and not job.cancel_requested
    assert context.work_dir_of(ref.id).exists()  # kept so a retry can resume


async def test_cancel_is_forced_after_the_grace_period(job_runner: JobRunner) -> None:
    """Acceptance 3, second half: a handler that never checkpoints is cancelled after
    ``jobs.cancel_grace_s``; its work dir is kept."""
    service = get_service()
    fast = service.get_cached(JobsSettings).model_copy(update={"cancel_grace_s": 0.05})
    service._values["jobs"] = fast  # below the settings minimum of 5 s, for a fast test
    gate = Gate(checkpoints=False)
    registry.register(JobType.CLEANUP, gate)
    ref = await cleanup_job()
    await wait_until(lambda: _started(gate, 1))
    gate.contexts[0].work_dir  # noqa: B018
    await queue.cancel(ref.id)
    job = await wait_status(ref.id, "cancelled", timeout=2)
    assert job.error_code is None
    assert context.work_dir_of(ref.id).exists()


async def test_pause_running_job_at_checkpoint_then_resume(job_runner: JobRunner) -> None:
    gate = Gate()
    registry.register(JobType.CLEANUP, gate)
    ref = await cleanup_job()
    await wait_until(lambda: _started(gate, 1))
    await queue.pause(ref.id)
    job = await wait_status(ref.id, "paused")
    assert job.pause_reason == "user" and not job.pause_requested
    gate.release.set()
    await queue.resume(ref.id)
    await wait_status(ref.id, "completed")
    assert gate.started == [ref.id, ref.id]


async def test_transient_error_requeues_with_delay_until_max_attempts(
    job_runner: JobRunner, clock: Clock
) -> None:
    """Acceptance 4: retryable errors go back to the queue after jobs.retry_delays_s until
    max_attempts, then the job fails with the error's code."""
    await put_settings("jobs", retryDelaysS=[60, 300], maxAttempts=3)
    calls: list[int] = []

    async def handler(ctx: JobContext) -> None:
        calls.append(ctx.attempt)
        raise UpstreamError("transcription server answered 503", code="transcription_failed")

    registry.register(JobType.CLEANUP, handler)
    ref = await cleanup_job()
    job = await wait_until_attempt(ref.id, 1)
    assert job.status == "queued" and job.error_code == "transcription_failed"
    assert job.not_before == clock.now.replace(microsecond=0) + _seconds(60)
    clock.advance(59)
    assert await queue.claim(Lane.SYSTEM, [JobType.CLEANUP]) is None  # not before the delay
    clock.advance(1)
    registry.wake(Lane.SYSTEM)
    job = await wait_until_attempt(ref.id, 2)
    assert job.not_before == clock.now.replace(microsecond=0) + _seconds(300)
    clock.advance(300)
    registry.wake(Lane.SYSTEM)
    job = await wait_status(ref.id, "failed")
    assert calls == [0, 1, 2] and job.attempt == 3 and job.error_code == "transcription_failed"
    assert job.error_message == "transcription server answered 503"


def _seconds(n: int) -> timedelta:
    return timedelta(seconds=n)


async def wait_until_attempt(job_id: int, attempt: int) -> Job:
    """The job after its handler failed for the ``attempt``-th time and it left ``running``."""
    with anyio.fail_after(5):
        while (job := await job_row(job_id)).attempt < attempt or job.status == "running":
            await asyncio.sleep(0.01)
    return job


async def test_permanent_error_fails_with_its_code_and_redacted_message(
    job_runner: JobRunner,
) -> None:
    from parlarr.core import redact

    redact.register_secret("sk-invented-secret-123")

    async def handler(ctx: JobContext) -> None:
        raise ParlarrError("key sk-invented-secret-123 rejected", code="provider_not_configured")

    async def crash(ctx: JobContext) -> None:
        raise RuntimeError("boom")

    registry.register(JobType.CLEANUP, handler)
    registry.register(JobType.BACKUP, crash)
    ref = await cleanup_job()
    other = await queue.enqueue(
        JobType.BACKUP, TaskPayload(), title="b", requested_by=RequestedBy.UI
    )
    job = await wait_status(ref.id, "failed")
    assert job.error_code == "provider_not_configured" and job.attempt == 0
    assert "sk-invented-secret-123" not in (job.error_message or "")
    crashed = await wait_status(other.id, "failed")
    assert (crashed.error_code, crashed.error_message) == ("internal_error", "boom")


async def test_graceful_shutdown_returns_running_jobs_to_queued(job_runner: JobRunner) -> None:
    gate = Gate()
    registry.register(JobType.CLEANUP, gate)
    ref = await cleanup_job()
    await wait_until(lambda: _started(gate, 1))
    await workers.stop(grace=1)
    job = await job_row(ref.id)
    assert job.status == "queued" and job.attempt == 0
    await workers.start()
    gate.release.set()
    await wait_status(ref.id, "completed")


async def test_handler_ignoring_shutdown_is_cancelled_and_left_for_recovery(
    job_runner: JobRunner,
) -> None:
    gate = Gate(checkpoints=False)
    registry.register(JobType.CLEANUP, gate)
    ref = await cleanup_job()
    await wait_until(lambda: _started(gate, 1))
    await workers.stop(grace=0.05)
    assert (await job_row(ref.id)).status == "running"  # as after a crash
    assert await queue.recover() == 1
    await workers.start()
    gate.release.set()
    await wait_status(ref.id, "completed")


async def test_stop_lets_a_dispatcher_finish_its_claim(
    job_runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #82: a claim cancelled in the middle of its UPDATE could keep the SQLite write lock
    and stall every other writer for the busy timeout. Dispatchers now return instead."""
    entered, release = asyncio.Event(), asyncio.Event()
    outcomes: list[str] = []
    real_claim = queue.claim

    async def slow_claim(lane: Lane, types: object) -> Job | None:
        if lane is not Lane.SYSTEM:
            return await real_claim(lane, types)  # type: ignore[arg-type]
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            outcomes.append("cancelled")
            raise
        outcomes.append("finished")
        return None

    monkeypatch.setattr(queue, "claim", slow_claim)
    registry.wake(Lane.SYSTEM)
    await asyncio.wait_for(entered.wait(), 5)
    stopping = asyncio.create_task(workers.stop(grace=1))
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.wait_for(stopping, 5)
    assert outcomes == ["finished"]


async def test_stop_cancels_a_dispatcher_whose_claim_hangs(
    job_runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    outcomes: list[str] = []
    real_claim = queue.claim

    async def stuck_claim(lane: Lane, types: object) -> Job | None:
        if lane is not Lane.SYSTEM:
            return await real_claim(lane, types)  # type: ignore[arg-type]
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            outcomes.append("cancelled")
            raise
        return None

    monkeypatch.setattr(queue, "claim", stuck_claim)
    monkeypatch.setattr(workers, "DISPATCH_STOP_S", 0.05)
    registry.wake(Lane.SYSTEM)
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.wait_for(workers.stop(grace=1), 5)
    assert outcomes == ["cancelled"]


async def test_lesson7_completed_batches_survive_restart(job_runner: JobRunner) -> None:
    """Spec lesson 7 / acceptance 2: after a crash mid-stage, the restarted job skips the
    completed stage and batches (their files exist) and redoes only the interrupted batch."""
    hold = asyncio.Event()
    processed: list[int] = []
    finished_at: dict[str, object] = {}

    async def handler(ctx: JobContext) -> None:
        await ctx.init_stages(["transcribe", "translate"])
        stages = {s.stage: s for s in await ctx.stages()}
        if stages["transcribe"].status is not StageStatus.COMPLETED:
            await ctx.set_stage("transcribe", StageStatus.RUNNING)
            await ctx.set_stage("transcribe", StageStatus.COMPLETED, data={"chunks": 2})
        await ctx.set_stage("translate", StageStatus.RUNNING)
        batches = await ctx.plan_batches("translate", [(0, 3), (4, 7), (8, 11), (12, 13)])
        (ctx.work_dir / "translate").mkdir(exist_ok=True)
        for batch in batches:
            path = ctx.work_dir / "translate" / f"batch_{batch.batch_index:03d}.json"
            if batch.status is StageStatus.COMPLETED and path.exists():
                continue
            await ctx.checkpoint()
            await ctx.set_batch("translate", batch.batch_index, StageStatus.RUNNING)
            if batch.batch_index == 2 and not hold.is_set():
                await asyncio.Event().wait()  # crash here: the process dies mid-batch
            processed.append(batch.batch_index)
            context.write_json_atomic(path, {"cues": [batch.first_item, batch.last_item]})
            await ctx.set_batch("translate", batch.batch_index, StageStatus.COMPLETED)
        await ctx.set_stage("translate", StageStatus.COMPLETED)
        finished_at["transcribe"] = {s.stage: s for s in await ctx.stages()}["transcribe"]

    registry.register(JobType.GENERATE, handler)
    ref = await generate(1)
    await wait_until(lambda: _batch_running(ref.id, 2))
    await workers.stop(grace=0)  # no checkpoint reached: the job stays `running`
    assert (await job_row(ref.id)).status == "running"
    assert await queue.recover() == 1
    hold.set()
    await workers.start()
    job = await wait_status(ref.id, "completed")
    assert processed == [0, 1, 2, 3]  # batches 0 and 1 ran once, batch 2 was redone
    assert job.attempt == 0


async def _batch_running(job_id: int, index: int) -> bool:
    async with session_scope() as session:
        batch = await session.get(JobBatch, (job_id, "translate", index))
    return batch is not None and batch.status == "running"


async def test_limiter_resize_on_settings_update(job_runner: JobRunner) -> None:
    assert resources.limiter(Resource.TRANSLATION).total_tokens == 4
    assert resources.limiter(Resource.FFMPEG).total_tokens == 2
    await put_settings("jobs", translationLimit=7, ffmpegLimit=1, transcriptionLimit=3)
    await wait_until(lambda: _tokens(Resource.TRANSLATION, 7))
    assert resources.limiter(Resource.FFMPEG).total_tokens == 1
    assert resources.limiter(Resource.TRANSCRIPTION).total_tokens == 3


async def _tokens(resource: Resource, total: int) -> bool:
    return resources.limiter(resource).total_tokens == total


async def test_resource_limits_concurrency_across_jobs(job_runner: JobRunner) -> None:
    await put_settings("jobs", maxConcurrentJobs=4, ffmpegLimit=1)
    inside, peak = 0, 0
    release = asyncio.Event()

    async def handler(ctx: JobContext) -> None:
        nonlocal inside, peak
        async with ctx.resource(Resource.FFMPEG):
            inside += 1
            peak = max(peak, inside)
            await release.wait()
            inside -= 1

    registry.register(JobType.GENERATE, handler)
    jobs = [await generate(n) for n in range(3)]
    await wait_until(lambda: _all_running(jobs))
    await wait_until(_two_waiting)
    assert peak == 1
    release.set()
    for ref in jobs:
        await wait_status(ref.id, "completed")


async def _two_waiting() -> bool:
    return resources.limiter(Resource.FFMPEG).statistics().tasks_waiting == 2


async def _all_running(refs: list[queue.JobRef]) -> bool:
    return [(await job_row(r.id)).status for r in refs] == ["running"] * len(refs)


async def test_progress_events_are_throttled_and_eta_needs_five_percent(
    job_db: None, clock: Clock
) -> None:
    """Acceptance 7: at most one job.progress per 500 ms per job; ETA is null below 5 %."""
    from tests.plugins.jobs import make_job

    job = await make_job("running")
    ctx = context.WorkerContext(job)
    log = EventLog(events.EventType.JOB_PROGRESS)
    ctx.progress(stage="translate", stage_progress=0.01, overall=0.04)
    for step in range(7):  # 7 x 62.5 ms = 437.5 ms: still one event
        clock.advance(0.0625)
        ctx.progress(stage="translate", stage_progress=0.1 * step, overall=0.04)
    assert len(log.of(events.EventType.JOB_PROGRESS)) == 1
    clock.advance(0.0625)  # 500 ms after the first event
    ctx.progress(stage="translate", stage_progress=0.5, overall=0.25, done=3, total=8)
    progress = log.of(events.EventType.JOB_PROGRESS)
    assert len(progress) == 2
    assert progress[0]["etaSeconds"] is None  # below 5 %
    assert progress[1]["etaSeconds"] == 2  # 0.5 s elapsed x (1 - 0.25) / 0.25 = 1.5, rounded
    assert (progress[1]["done"], progress[1]["total"]) == (3, 8)
    log.close()


async def test_progress_is_written_at_most_every_two_seconds_and_at_boundaries(
    job_db: None, clock: Clock
) -> None:
    from tests.plugins.jobs import make_job

    job = await make_job("running")
    ctx = context.WorkerContext(job)
    await ctx.init_stages(["translate"])
    ctx.progress(stage="translate", stage_progress=0.2, overall=0.2)
    await ctx.checkpoint()
    assert (await job_row(job.id)).progress == 0  # under 2 s since the last write
    clock.advance(2)
    await ctx.checkpoint()
    assert (await job_row(job.id)).progress == 0.2
    ctx.progress(stage="translate", stage_progress=0.3, overall=0.3)
    await ctx.set_stage("translate", StageStatus.RUNNING)  # boundary: always written
    stored = await job_row(job.id)
    assert (stored.progress, stored.current_stage) == (0.3, "translate")


async def test_context_stages_and_batches_are_idempotent(job_db: None) -> None:
    from parlarr.translate.base import TokenUsage
    from tests.plugins.jobs import make_job

    job = await make_job("running")
    ctx = context.WorkerContext(job)
    await ctx.init_stages(["probe", "translate"])
    await ctx.init_stages(["probe", "translate"])
    assert [(s.stage, s.position, s.status) for s in await ctx.stages()] == [
        ("probe", 0, StageStatus.PENDING),
        ("translate", 1, StageStatus.PENDING),
    ]
    first = await ctx.plan_batches("translate", [(0, 3), (4, 5)])
    again = await ctx.plan_batches("translate", [(0, 1)])  # boundaries are computed once
    assert first == again and [(b.first_item, b.last_item) for b in first] == [(0, 3), (4, 5)]
    await ctx.set_batch("translate", 0, StageStatus.RUNNING)
    usage = TokenUsage(input_tokens=100, output_tokens=40, cached_input_tokens=10)
    await ctx.set_batch("translate", 0, StageStatus.COMPLETED, usage=usage, cost_microusd=1234)
    batch = (await ctx.batches("translate"))[0]
    assert (batch.status, batch.attempt) == (StageStatus.COMPLETED, 1)
    await ctx.set_stage("probe", StageStatus.RUNNING)
    await ctx.set_stage("probe", StageStatus.COMPLETED, data={"tracks": 2})
    await ctx.set_stage("translate", StageStatus.FAILED, error="bad cue 3")
    stages = {s.stage: s for s in await ctx.stages()}
    assert stages["probe"].data == {"tracks": 2} and stages["probe"].attempt == 1
    assert stages["translate"].status is StageStatus.FAILED


async def test_snapshot_is_stored_and_copied_into_the_work_dir(job_db: None) -> None:
    from tests.plugins.jobs import make_job

    job = await make_job("running")
    ctx = context.WorkerContext(job)
    assert ctx.snapshot is None
    await ctx.save_snapshot({"translation": {"batch_size": 4}})
    assert ctx.snapshot == {"translation": {"batch_size": 4}}
    assert (await job_row(job.id)).snapshot == {"translation": {"batch_size": 4}}
    saved = json.loads((ctx.work_dir / "settings.json").read_text())
    assert saved == {"translation": {"batch_size": 4}}
    assert not list(ctx.work_dir.glob("*.parlarr-tmp"))


@pytest.mark.parametrize(("action", "status"), [("cancel", "cancelled"), ("pause", "paused")])
async def test_cancel_or_pause_between_claim_and_start_is_not_lost(
    job_db: None, action: str, status: str
) -> None:
    """A request that arrives after the claim but before the context is registered (so
    queue.cancel/pause finds no context) is read from the row when execute starts."""
    ran: list[int] = []

    async def handler(ctx: JobContext) -> None:
        ran.append(ctx.job_id)  # returns at once, never checkpoints

    registry.register(JobType.CLEANUP, handler)
    ref = await cleanup_job()
    job = await queue.claim(Lane.SYSTEM, [JobType.CLEANUP])
    assert job is not None and job.id == ref.id
    await getattr(queue, action)(ref.id)
    final = await workers.execute(job)
    assert final.status == status and ran == []


async def _units(job_id: int) -> tuple[str, str]:
    async with session_scope() as session:
        stage = await session.get(JobStage, (job_id, "translate"))
        batch = await session.get(JobBatch, (job_id, "translate", 0))
    assert stage is not None and batch is not None
    return stage.status, batch.status


async def test_interrupted_runs_leave_no_running_stage_or_batch(job_runner: JobRunner) -> None:
    """Pause, graceful shutdown and cancel reset this job's running stage and batch to pending
    (GET /jobs/{id} must not show a running unit of a job that is not running)."""

    async def handler(ctx: JobContext) -> None:
        await ctx.init_stages(["translate"])
        await ctx.set_stage("translate", StageStatus.RUNNING)
        await ctx.plan_batches("translate", [(0, 9)])
        await ctx.set_batch("translate", 0, StageStatus.RUNNING)
        while True:
            await ctx.checkpoint()
            await asyncio.sleep(0.005)

    registry.register(JobType.GENERATE, handler)
    ref = await generate(1)
    await wait_until(lambda: _batch_running(ref.id, 0))
    await queue.pause(ref.id)
    await wait_status(ref.id, "paused")
    assert await _units(ref.id) == ("pending", "pending")

    await queue.resume(ref.id)
    await wait_until(lambda: _batch_running(ref.id, 0))
    await workers.stop(grace=1)
    assert (await job_row(ref.id)).status == "queued"
    assert await _units(ref.id) == ("pending", "pending")

    await workers.start()
    await wait_until(lambda: _batch_running(ref.id, 0))
    await queue.cancel(ref.id)
    await wait_status(ref.id, "cancelled")
    assert await _units(ref.id) == ("pending", "pending")


async def test_eta_counts_only_the_progress_of_this_run(job_db: None, clock: Clock) -> None:
    """Resumed at 90 %: 5 % more in 1 s leaves 5 % to go, so the ETA is 1 s (not 0 s)."""
    from tests.plugins.jobs import make_job

    ctx = context.WorkerContext(await make_job("running", progress=0.9))
    clock.advance(1)
    ctx.progress(stage="translate", stage_progress=0.5, overall=0.95)
    assert ctx.eta_s == 1
    fresh = context.WorkerContext(await make_job("running", active_key="f" * 64))
    clock.advance(1)
    fresh.progress(stage="translate", stage_progress=0.5, overall=0.5)
    assert fresh.eta_s == 1


async def test_stage_batch_and_warning_messages_are_redacted(job_db: None) -> None:
    """SEC-44: stage and batch errors and warnings go through core.redact like error_message."""
    from parlarr.core.redact import register_secret
    from tests.plugins.jobs import make_job

    secret = "invented-secret-key-0123456789"
    register_secret(secret)
    ctx = context.WorkerContext(await make_job("running"))
    await ctx.init_stages(["translate"])
    await ctx.plan_batches("translate", [(0, 3)])
    await ctx.set_batch("translate", 0, StageStatus.FAILED, error=f"401 for key {secret}")
    await ctx.set_stage("translate", StageStatus.FAILED, error=f"rejected {secret}")
    ctx.warn("invented_warning", f"retried with {secret}")
    await ctx.flush()
    async with session_scope() as session:
        stage = await session.get(JobStage, (ctx.job_id, "translate"))
        batch = await session.get(JobBatch, (ctx.job_id, "translate", 0))
    job = await job_row(ctx.job_id)
    stored = [stage.error if stage else "", batch.error if batch else "", str(job.warnings)]
    assert all(secret not in text and text for text in stored)


async def test_recover_leaves_live_cli_jobs_alone_and_fails_dead_ones(
    job_db: None, clock: Clock
) -> None:
    """A running CLI job is never requeued (a worker would duplicate its work and spend):
    with a fresh heartbeat it is left to its process, once stale it fails."""
    from tests.plugins.jobs import make_job

    cli = await make_job("running", requested_by="cli", inline=True, updated_at=clock.now)
    ctx = context.WorkerContext(cli)
    await ctx.init_stages(["translate"])
    await ctx.set_stage("translate", StageStatus.RUNNING)
    assert await queue.recover() == 0
    assert (await job_row(cli.id)).status == "running"
    clock.advance(queue.INLINE_STALE_S + 1)
    assert await queue.recover() == 0
    job = await job_row(cli.id)
    assert (job.status, job.error_code) == ("failed", "cli_interrupted")
    assert job.active_key is None and job.finished_at == clock.now
    assert (await ctx.stages())[0].status is StageStatus.PENDING


@pytest.mark.parametrize(("start", "requeue"), [("failed", "retry"), ("paused", "resume")])
async def test_requeued_cli_job_on_a_server_worker_is_not_an_inline_run(
    job_db: None, clock: Clock, start: str, requeue: str
) -> None:
    """Retry and resume put a CLI job back in the queue with requested_by still cli. Once a
    server worker claims it, the run has no heartbeat: the stale-inline sweep must leave it
    alone, and crash recovery must requeue it like any other server run (section 4.6)."""
    from tests.plugins.jobs import make_job

    cli = await make_job(start, requested_by="cli", inline=True, max_attempts=1)
    if requeue == "retry":
        await queue.retry(cli.id)
    else:
        await queue.resume(cli.id)
    gate = Gate(checkpoints=False)
    registry.register(JobType.CLEANUP, gate)
    claimed = await queue.claim(Lane.SYSTEM, [JobType.CLEANUP])
    assert claimed is not None and claimed.id == cli.id and not claimed.inline
    run = asyncio.create_task(workers.execute(claimed))
    await wait_until(lambda: _started(gate, 1))
    clock.advance(queue.INLINE_STALE_S + 1)  # a slow handler: no progress flush for a minute
    assert await queue.fail_stale_inline() == 0
    assert (await job_row(cli.id)).status == "running"
    gate.release.set()
    with anyio.fail_after(5):
        assert (await run).status == "completed"

    # After a crash mid-run, recovery requeues the job instead of failing it.
    await queue.update_job(cli.id, ("completed",), status="running")
    clock.advance(queue.INLINE_STALE_S + 1)
    assert await queue.recover() == 1
    assert (await job_row(cli.id)).status == "queued"


async def test_cli_run_heartbeats_and_obeys_a_cancel_from_another_process(
    job_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run_inline refreshes updated_at and reads cancel_requested from the row, so a cancel
    made through the server's API (which has no context for the CLI's job) stops the run."""
    monkeypatch.setattr(workers, "HEARTBEAT_S", 0.01)
    gate = Gate()
    registry.register(JobType.CLEANUP, gate)
    run = asyncio.create_task(
        queue.run_inline(JobType.CLEANUP, TaskPayload(), title="Cleanup", on_progress=print)
    )
    await wait_until(lambda: _started(gate, 1))
    job_id = gate.started[0]
    first_beat = (await job_row(job_id)).updated_at
    await wait_until(lambda: _beat_after(job_id, first_beat))
    context.RUNNING.clear()  # the server process has no context for this job
    await queue.update_job(job_id, ("running",), cancel_requested=True)
    with anyio.fail_after(5):
        summary = await run
    assert summary.status == "cancelled"


async def _beat_after(job_id: int, previous: object) -> bool:
    return (await job_row(job_id)).updated_at != previous

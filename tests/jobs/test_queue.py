"""Queue API: enqueue and dedupe, the state machine of 01-architecture.md section 4.2, claims,
crash recovery (R1), retry and the blocklist (PR-09)."""

import asyncio
from pathlib import Path

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import Conflict, NotFound, ParlarrError
from parlarr.db.models.jobs import BlocklistEntry, Job, JobBatch, JobStage, UsageLedger
from parlarr.db.session import session_scope
from parlarr.jobs import context, payloads, queue, registry
from parlarr.jobs.payloads import (
    GeneratePayload,
    JobType,
    Lane,
    LibrarySyncPayload,
    ProbePayload,
    RequestedBy,
    TaskPayload,
)
from tests.plugins.jobs import Clock, EventLog, job_row, make_job

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("job_db")]

GEN = GeneratePayload(video_path="/media/tv/Invented Show/S01E01.mkv", language="fr")


async def enqueue_generate(payload: GeneratePayload = GEN, **kwargs: object) -> queue.JobRef:
    ref = await queue.enqueue_generate(
        payload, title="Invented Show S01E01", requested_by=RequestedBy.UI, **kwargs
    )
    assert ref is not None
    return ref


async def test_dedupe_keys_follow_section_4_9() -> None:
    assert payloads.dedupe_key(JobType.GENERATE, GEN) == f"generate:{GEN.video_path}:fr"
    auto = GeneratePayload(video_path="/m/a.mkv")
    assert payloads.dedupe_key(JobType.GENERATE, auto) == "generate:/m/a.mkv:auto"
    assert payloads.dedupe_key(JobType.PROBE, ProbePayload(video_path="/m/a.mkv")) == (
        "probe:/m/a.mkv"
    )
    assert payloads.dedupe_key(JobType.LIBRARY_SYNC, LibrarySyncPayload()) == "library_sync:all"
    assert (
        payloads.dedupe_key(JobType.LIBRARY_SYNC, LibrarySyncPayload(connection_id=3))
        == "library_sync:3"
    )
    assert payloads.dedupe_key(JobType.CLEANUP, TaskPayload()) == "task:cleanup"
    auto_generate = payloads.AutoGeneratePayload(trigger="manual")
    assert payloads.dedupe_key(JobType.AUTO_GENERATE, auto_generate) is None


async def test_every_job_type_has_a_lane_and_payload() -> None:
    assert set(payloads.JOB_TYPES) == set(JobType)
    assert payloads.JOB_TYPES[JobType.GENERATE][0] is Lane.MEDIA
    assert payloads.JOB_TYPES[JobType.PROBE][0] is Lane.PROBE
    others = set(JobType) - {JobType.GENERATE, JobType.PROBE}
    assert {payloads.JOB_TYPES[t][0] for t in others} == {Lane.SYSTEM}


async def test_enqueue_stores_a_queued_job_and_publishes_created() -> None:
    log = EventLog(events.EventType.JOB_CREATED)
    ref = await enqueue_generate(priority=payloads.Priority.HIGH)
    assert ref.created and ref.status == "queued"
    job = await job_row(ref.id)
    assert (job.type, job.lane, job.status, job.priority) == ("generate", "media", "queued", 10)
    assert (job.video_path, job.language, job.requested_by) == (GEN.video_path, "fr", "ui")
    assert job.payload["video_path"] == GEN.video_path  # snake_case storage (A§3.1)
    assert job.max_attempts == 3 and job.attempt == 0 and job.active_key
    assert [e["job"]["id"] for e in log.of(events.EventType.JOB_CREATED)] == [ref.id]
    log.close()


async def test_duplicate_enqueue_returns_the_existing_job_created_false() -> None:
    """Acceptance 5 (CQ-50)."""
    first = await enqueue_generate()
    second = await enqueue_generate()
    assert (second.id, second.created) == (first.id, False)
    other_language = await enqueue_generate(GEN.model_copy(update={"language": "es"}))
    assert other_language.created
    regenerate = await enqueue_generate(GEN.model_copy(update={"regenerate": True}))
    assert regenerate.id == first.id  # regenerate=true does not bypass an active job
    async with session_scope() as session:
        assert await session.scalar(sa.select(sa.func.count(Job.id))) == 2


async def test_concurrent_duplicate_enqueues_create_one_job() -> None:
    refs = await asyncio.gather(*(enqueue_generate() for _ in range(8)))
    assert len({r.id for r in refs}) == 1
    assert sum(r.created for r in refs) == 1


async def test_finished_job_frees_its_dedupe_key() -> None:
    first = await enqueue_generate()
    await queue.cancel(first.id)
    second = await enqueue_generate()
    assert second.created and second.id != first.id
    assert (await job_row(first.id)).active_key is None


async def test_enqueue_generate_respects_the_blocklist_unless_manual() -> None:
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=GEN.video_path, language="fr", reason="test"))
    blocked = await queue.enqueue_generate(
        GEN, title="x", requested_by=RequestedBy.RULE, priority=payloads.Priority.LOW
    )
    assert blocked is None
    manual = await enqueue_generate(respect_blocklist=False)
    assert manual.created
    assert await queue.is_blocklisted(GEN.video_path, "fr")
    assert not await queue.is_blocklisted(GEN.video_path, "es")
    assert not await queue.is_blocklisted(GEN.video_path, None)


async def test_all_languages_blocklist_row_blocks_every_language() -> None:
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=GEN.video_path, language=None, reason="test"))
    assert await queue.is_blocklisted(GEN.video_path, "fr")
    assert await queue.is_blocklisted(GEN.video_path, None)
    assert not await queue.is_blocklisted("/media/other.mkv", "fr")


# --- state machine (01-architecture.md section 4.2, CQ-40) ---

ACTIONS = {
    "pause": queue.pause,
    "cancel": queue.cancel,
    "resume": queue.resume,
    "retry": queue.retry,
}


@pytest.mark.parametrize(
    ("start", "action", "end"),
    [
        ("queued", "pause", "paused"),
        ("queued", "cancel", "cancelled"),
        ("paused", "cancel", "cancelled"),
        ("paused", "resume", "queued"),
        ("paused", "pause", "paused"),  # idempotent
        ("failed", "retry", "queued"),
        ("cancelled", "retry", "queued"),
        ("running", "cancel", "running"),  # acknowledged at the next checkpoint
        ("running", "pause", "running"),  # acknowledged at the next checkpoint
        ("queued", "resume", Conflict),
        ("queued", "retry", Conflict),
        ("running", "retry", Conflict),
        ("completed", "retry", Conflict),  # completed is final
        ("completed", "cancel", Conflict),
        ("failed", "cancel", Conflict),
        ("completed", "pause", Conflict),
        ("cancelled", "resume", Conflict),
    ],
)
async def test_state_machine_transitions(start: str, action: str, end: object) -> None:
    job = await make_job(start, active_key=None if start in payloads.TERMINAL else "k" * 64)
    log = EventLog()
    if end is Conflict:
        with pytest.raises(Conflict):
            await ACTIONS[action](job.id)
        assert (await job_row(job.id)).status == start
        assert log.of(events.EventType.JOB_UPDATED) == []
        log.close()
        return
    result = await ACTIONS[action](job.id)
    stored = await job_row(job.id)
    assert result.status == stored.status == end
    updates = log.of(events.EventType.JOB_UPDATED)
    if end != start:
        assert [u["job"]["status"] for u in updates] == [end]
        assert stored.updated_at > job.updated_at or stored.updated_at == job.updated_at
    if end in payloads.TERMINAL:
        assert stored.active_key is None and stored.finished_at is not None
        assert [e["job"]["id"] for e in log.of(events.EventType.JOB_CANCELLED)] == [job.id]
    if start == "running":
        assert stored.cancel_requested == (action == "cancel")
        assert stored.pause_requested == (action == "pause")
    log.close()


async def test_unknown_job_is_not_found() -> None:
    for action in ACTIONS.values():
        with pytest.raises(NotFound):
            await action(999)
    with pytest.raises(NotFound):
        await queue.remove(999)


async def test_pause_and_resume_with_override_budget(clock: Clock) -> None:
    job = await make_job("paused", pause_reason="budget_job", active_key="a" * 64)
    resumed = await queue.resume(job.id, override_budget=True)
    stored = await job_row(job.id)
    assert resumed.status == "queued" and resumed.pause_reason is None
    assert stored.budget_override and stored.not_before is None


async def test_resume_withdraws_an_unacknowledged_pause_request() -> None:
    job = await make_job("running", pause_requested=True, active_key="b" * 64)
    await queue.resume(job.id)
    assert not (await job_row(job.id)).pause_requested


async def test_retry_resumes_and_from_scratch_wipes_progress(tmp_path: Path) -> None:
    """R6 bookkeeping: retry keeps stages, batches and snapshot; fromScratch deletes them and
    the work dir."""
    job = await make_job(
        "failed",
        attempt=2,
        error_code="translation_failed",
        snapshot={"translation": {}},
        budget_override=True,
        finished_at=payloads.now(),
    )
    async with session_scope() as session:
        session.add(JobStage(job_id=job.id, stage="translate", position=0, status="completed"))
        session.add(
            JobBatch(
                job_id=job.id,
                stage="translate",
                batch_index=0,
                status="completed",
                first_item=0,
                last_item=3,
            )
        )
    work = context.work_dir_of(job.id)
    work.mkdir(parents=True)
    (work / "plan.json").write_text("{}")

    retried = await queue.retry(job.id)
    stored = await job_row(job.id)
    assert retried.status == "queued" and stored.attempt == 0 and stored.error_code is None
    assert not stored.budget_override  # a retry does not inherit an earlier override
    assert stored.snapshot == {"translation": {}} and work.exists()
    assert stored.active_key == queue._hash_key("task:cleanup")

    await queue.cancel(job.id)
    await queue.retry(job.id, from_scratch=True)
    stored = await job_row(job.id)
    assert stored.snapshot is None and not work.exists()
    async with session_scope() as session:
        for table in (JobStage, JobBatch):
            assert await session.scalar(sa.select(sa.func.count()).select_from(table)) == 0


async def test_retry_conflicts_with_an_active_duplicate() -> None:
    first = await enqueue_generate()
    await queue.cancel(first.id)
    await enqueue_generate()  # a new active job for the same file and language
    with pytest.raises(Conflict, match="active job"):
        await queue.retry(first.id)


async def test_set_priority_on_active_jobs_only() -> None:
    ref = await enqueue_generate()
    assert (await queue.set_priority(ref.id, 50)).priority == 50
    await queue.cancel(ref.id)
    with pytest.raises(Conflict):
        await queue.set_priority(ref.id, 1)


async def test_remove_deletes_terminal_job_its_rows_and_work_dir() -> None:
    job = await make_job("completed", finished_at=payloads.now())
    async with session_scope() as session:
        session.add(JobStage(job_id=job.id, stage="probe", position=0, status="completed"))
        session.add(
            UsageLedger(
                job_id=job.id, task="translation", provider="anthropic", model="m", cost_microusd=5
            )
        )
    context.work_dir_of(job.id).mkdir(parents=True)
    await queue.remove(job.id)
    assert not context.work_dir_of(job.id).exists()
    async with session_scope() as session:
        assert await session.get(Job, job.id) is None
        assert await session.scalar(sa.select(sa.func.count()).select_from(JobStage)) == 0
        ledger = (await session.scalars(sa.select(UsageLedger))).one()
        assert ledger.job_id is None and ledger.cost_microusd == 5
    running = await make_job("running")
    with pytest.raises(Conflict):
        await queue.remove(running.id)


async def test_recover_requeues_running_jobs_and_resets_running_stages() -> None:
    """R1: running jobs → queued with attempt and priority unchanged; running stages and
    batches → pending; completed ones stay completed; returns the number requeued."""
    job = await make_job("running", attempt=1, priority=7, active_key="c" * 64)
    other = await make_job("queued", active_key="d" * 64)
    cancelled = await make_job("running", cancel_requested=True, active_key="e" * 64)
    paused = await make_job("running", pause_requested=True, active_key="f" * 64)
    async with session_scope() as session:
        session.add_all(
            [
                JobStage(job_id=job.id, stage="transcribe", position=0, status="completed"),
                JobStage(job_id=job.id, stage="translate", position=1, status="running"),
                JobBatch(
                    job_id=job.id,
                    stage="translate",
                    batch_index=0,
                    status="completed",
                    first_item=0,
                    last_item=3,
                ),
                JobBatch(
                    job_id=job.id,
                    stage="translate",
                    batch_index=1,
                    status="running",
                    first_item=4,
                    last_item=7,
                ),
            ]
        )
    assert await queue.recover() == 1
    stored = await job_row(job.id)
    assert (stored.status, stored.attempt, stored.priority) == ("queued", 1, 7)
    assert (await job_row(other.id)).status == "queued"
    assert (await job_row(cancelled.id)).status == "cancelled"
    assert (await job_row(paused.id)).pause_reason == "user"
    async with session_scope() as session:
        stages = dict((await session.execute(sa.select(JobStage.stage, JobStage.status))).all())
        batches = dict(
            (await session.execute(sa.select(JobBatch.batch_index, JobBatch.status))).all()
        )
    assert stages == {"transcribe": "completed", "translate": "pending"}
    assert batches == {0: "completed", 1: "pending"}


async def test_claim_order_priority_then_id_and_not_before(clock: Clock) -> None:
    low = await make_job("queued", priority=-10)
    high = await make_job("queued", priority=10)
    later = await make_job("queued", priority=50, not_before=clock.now.replace(hour=13))
    normal = await make_job("queued", priority=0)
    order = []
    while (job := await queue.claim(Lane.SYSTEM, [JobType.CLEANUP])) is not None:
        order.append(job.id)
    assert order == [high.id, normal.id, low.id]
    clock.advance(3600)
    claimed = await queue.claim(Lane.SYSTEM, [JobType.CLEANUP])
    assert claimed is not None and claimed.id == later.id
    assert claimed.started_at == clock.now


async def test_claim_skips_types_without_a_handler() -> None:
    await make_job("queued", type="backup")
    assert await queue.claim(Lane.SYSTEM, [JobType.CLEANUP]) is None
    assert await queue.claim(Lane.SYSTEM, []) is None


async def test_dispatcher_claim_race_claims_each_job_once() -> None:
    """Two dispatchers claiming at the same time never get the same job."""
    jobs = [await make_job("queued") for _ in range(12)]

    async def dispatcher() -> list[int]:
        got = []
        while (job := await queue.claim(Lane.SYSTEM, [JobType.CLEANUP])) is not None:
            got.append(job.id)
        return got

    first, second = await asyncio.gather(dispatcher(), dispatcher())
    assert sorted(first + second) == [j.id for j in jobs]
    assert not set(first) & set(second)


async def test_run_inline_requires_a_handler() -> None:
    with pytest.raises(ParlarrError) as caught:
        await queue.run_inline(JobType.BACKUP, TaskPayload(), title="x", on_progress=print)
    assert caught.value.code == "no_handler"


async def test_run_inline_runs_in_the_foreground_and_reports_progress() -> None:
    async def handler(ctx: context.JobContext) -> TaskPayload:
        ctx.progress(stage="cleanup", stage_progress=0.5, overall=0.5, message="half")
        return TaskPayload(manual=True)

    registry.register(JobType.CLEANUP, handler)
    seen: list[events.JobProgress] = []
    done = await queue.run_inline(
        JobType.CLEANUP, TaskPayload(), title="CLI cleanup", on_progress=seen.append
    )
    assert done.status == "completed" and done.requested_by == "cli" and done.max_attempts == 1
    assert [p.overall for p in seen] == [0.5]
    assert (await job_row(done.id)).result == {"manual": True}
    await make_job("queued", active_key=queue._hash_key("task:cleanup"))
    with pytest.raises(Conflict):  # an active duplicate blocks a second inline run
        await queue.run_inline(JobType.CLEANUP, TaskPayload(), title="x", on_progress=print)

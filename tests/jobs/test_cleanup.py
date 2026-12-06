"""Task ``cleanup``: job history pruning and the work-dir age and size caps
(01-architecture.md section 4.11, PR-09 acceptance 11)."""

import asyncio
import os
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import ParlarrError
from parlarr.db.models.jobs import BlocklistEntry, Job, JobStage, UsageLedger
from parlarr.db.session import session_scope
from parlarr.jobs import context, maintenance, queue, registry
from parlarr.jobs.context import JobContext
from parlarr.jobs.maintenance import cleanup
from parlarr.jobs.payloads import JobType, RequestedBy, TaskPayload
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.settings.service import get_service
from tests.plugins.app import complete_setup, make_client, running_app
from tests.plugins.jobs import (
    Clock,
    JobRunner,
    job_row,
    make_job,
    put_settings,
    wait_status,
    wait_until,
)

pytestmark = pytest.mark.anyio

MB = 1024**2


async def run_cleanup() -> dict[str, int]:
    """Run the task through the queue, as the scheduler does."""
    maintenance.register()
    ref = await queue.enqueue(
        JobType.CLEANUP, TaskPayload(), title="Cleanup", requested_by=RequestedBy.SCHEDULE
    )
    job = await wait_status(ref.id, "completed", "failed")
    assert job.status == "completed", job.error_message
    assert job.result is not None
    return job.result


def work_dir(job_id: int, size: int = 1, age_days: float = 0, clock: Clock | None = None) -> None:
    path = context.work_dir_of(job_id)
    path.mkdir(parents=True, exist_ok=True)
    (path / "translated.json").write_bytes(b"x" * size)
    if clock is not None:
        stamp = (clock.now - timedelta(days=age_days)).timestamp()
        os.utime(path, (stamp, stamp))


async def test_cleanup_prunes_old_terminal_jobs_and_keeps_their_ledger_rows(
    job_runner: JobRunner, clock: Clock
) -> None:
    """Acceptance 11 (frozen clock)."""
    await put_settings("jobs", historyRetentionDays=30)
    old = clock.now - timedelta(days=31)
    recent = clock.now - timedelta(days=29)
    pruned = [
        await make_job(status, finished_at=old, type="generate", lane="media")
        for status in ("completed", "failed", "cancelled")
    ]
    kept_recent = await make_job("completed", finished_at=recent)
    kept_paused = await make_job("paused", finished_at=old, active_key="p" * 64)
    async with session_scope() as session:
        session.add(JobStage(job_id=pruned[0].id, stage="probe", position=0, status="completed"))
        session.add(
            UsageLedger(
                job_id=pruned[0].id,
                task="translation",
                provider="anthropic",
                model="m",
                cost_microusd=7,
            )
        )
        session.add(BlocklistEntry(video_path="/m/a.mkv", job_id=pruned[1].id, reason="x"))
    work_dir(pruned[1].id)

    result = await run_cleanup()
    assert result["pruned_jobs"] == 3
    async with session_scope() as session:
        left = set(await session.scalars(sa.select(Job.id)))
        ledger = (await session.scalars(sa.select(UsageLedger))).one()
        blocked = (await session.scalars(sa.select(BlocklistEntry))).one()
        stages = await session.scalar(sa.select(sa.func.count()).select_from(JobStage))
    assert {kept_recent.id, kept_paused.id} <= left
    assert not left & {j.id for j in pruned}
    assert (ledger.job_id, ledger.cost_microusd) == (None, 7)  # budgets are unaffected
    assert blocked.job_id is None and stages == 0
    assert not context.work_dir_of(pruned[1].id).exists()


async def test_cleanup_deletes_expired_then_oldest_work_dirs_over_the_size_cap(
    job_db: None, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kept dirs older than keep_failed_work_days go first, then the oldest until the total is
    under work_dir_max_gb; dirs of active jobs are never touched."""
    service = get_service()  # the media_management section (PR-10) holds the size cap
    monkeypatch.setitem(
        service._values,
        "media_management",
        MediaManagementSettings.model_construct(work_dir_max_gb=2.5 * MB / 1024**3),
    )
    expired = await make_job("failed", finished_at=clock.now - timedelta(days=8))
    oldest = await make_job("cancelled", finished_at=clock.now - timedelta(days=3))
    newer = await make_job("failed", finished_at=clock.now - timedelta(days=1))
    active = await make_job("paused", active_key="a" * 64)
    work_dir(expired.id, MB)
    work_dir(oldest.id, MB)
    work_dir(newer.id, MB)
    work_dir(active.id, MB)
    work_dir(9999, 1, age_days=10, clock=clock)  # orphan: its job no longer exists
    (context.work_root() / "not-a-job").mkdir()

    ctx = context.WorkerContext(await make_job("running", active_key="r" * 64))
    result = await cleanup.run(ctx)
    remaining = {p.name for p in context.work_root().iterdir()}
    # 4 MB of job dirs: expired and orphan go by age, then oldest for size (2 MB <= 2.5 MB).
    assert remaining == {str(newer.id), str(active.id), "not-a-job"}
    assert (result.deleted_dirs, result.freed_bytes, result.pruned_jobs) == (3, 2 * MB + 1, 0)
    assert (await job_row(active.id)).status == "paused"


async def test_cleanup_reads_media_management_limits_when_present(job_db: None) -> None:
    from parlarr.core.models import CamelModel
    from parlarr.settings.service import get_service

    class MediaManagement(CamelModel):
        keep_failed_work_days: int = 0
        work_dir_max_gb: float = 1.0

    service = get_service()
    service._values["media_management"] = MediaManagement()
    try:
        assert await cleanup._media_limits() == (0, 1.0)
    finally:
        del service._values["media_management"]
    assert await cleanup._media_limits() == (7, 5.0)


async def test_cleanup_without_work_root_does_nothing(job_db: None) -> None:
    assert cleanup.scan(context.work_root() / "missing") == []


async def test_cleanup_skips_a_dir_whose_job_was_retried_after_the_scan(
    job_db: None, clock: Clock
) -> None:
    """SEC-36: the job's status is read again just before its dir is deleted."""
    expired = await make_job("failed", finished_at=clock.now - timedelta(days=8))
    work_dir(expired.id, MB)

    class RetryDuringCleanup(context.WorkerContext):
        async def checkpoint(self) -> None:
            if (await job_row(expired.id)).status == "failed":
                await queue.retry(expired.id)  # the API retries it between scan and delete
            await super().checkpoint()

    ctx = RetryDuringCleanup(await make_job("running", active_key="r" * 64))
    result = await cleanup.run(ctx)
    assert result.deleted_dirs == 0
    assert context.work_dir_of(expired.id).exists()
    assert (await job_row(expired.id)).status == "queued"


# --- issue #120: the work-dir limits apply as soon as a job fails or is cancelled ---


def sparse_work_dir(job_id: int, size: int) -> Path:
    """A work dir whose audio extract has ``size`` bytes without using the disk (sparse)."""
    path = context.work_dir_of(job_id)
    path.mkdir(parents=True, exist_ok=True)
    with (path / "audio.wav").open("wb") as audio:
        audio.truncate(size)
    return path


async def wait_removed(path: Path) -> None:
    async def removed() -> bool:
        return not path.exists()

    await wait_until(removed)


async def test_a_failing_job_applies_the_work_dir_cap_at_once(
    job_runner: JobRunner, clock: Clock
) -> None:
    """600 MB of kept dirs against a 0.5 GB cap: the oldest goes when the new job fails, without
    waiting for the scheduled cleanup task."""
    await put_settings("media_management", workDirMaxGb=0.5)
    oldest = await make_job("failed", finished_at=clock.now - timedelta(days=2))
    older = await make_job("cancelled", finished_at=clock.now - timedelta(days=1))
    sparse_work_dir(oldest.id, 300 * MB)
    sparse_work_dir(older.id, 200 * MB)

    async def fail(ctx: JobContext) -> None:
        sparse_work_dir(ctx.job_id, 100 * MB)
        raise ParlarrError("an invented permanent failure")

    registry.register(JobType.UPDATE_CHECK, fail)
    ref = await queue.enqueue(
        JobType.UPDATE_CHECK, TaskPayload(), title="Fails", requested_by=RequestedBy.SYSTEM
    )
    assert (await wait_status(ref.id, "failed")).status == "failed"
    await wait_removed(context.work_dir_of(oldest.id))
    assert context.work_dir_of(older.id).exists()  # 300 MB left: under the cap
    assert context.work_dir_of(ref.id).exists()  # a retry can resume from it


async def test_cancelling_a_paused_job_over_http_applies_the_work_dir_cap(
    db_url: str, clock: Clock
) -> None:
    """The cancel route (a paused job is cancelled at once, outside any worker) also triggers it."""
    async with running_app() as app:
        done = await complete_setup(app)
        await put_settings("media_management", workDirMaxGb=0.5)
        oldest = await make_job("failed", finished_at=clock.now - timedelta(days=1))
        paused = await make_job("paused", pause_reason="user", active_key="p" * 64)
        sparse_work_dir(oldest.id, 400 * MB)
        sparse_work_dir(paused.id, 200 * MB)
        async with make_client(app, api_key=done.api_key) as client:
            response = await client.post(f"/api/v1/jobs/{paused.id}/cancel")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "cancelled"
        await wait_removed(context.work_dir_of(oldest.id))
        assert context.work_dir_of(paused.id).exists()


async def test_bursts_of_ended_jobs_coalesce_into_one_more_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bulk cancel publishes one event per job; they share at most one extra pass."""
    calls = 0
    gate = asyncio.Event()

    async def counting_prune() -> tuple[int, int]:
        nonlocal calls
        calls += 1
        await gate.wait()
        return 0, 0

    monkeypatch.setattr(cleanup, "prune_work_dirs", counting_prune)
    event = events.Event(type=events.EventType.JOB_CANCELLED, data={})
    tasks = [asyncio.create_task(cleanup.on_job_ended(event)) for _ in range(20)]
    await asyncio.sleep(0.05)
    assert calls == 1
    gate.set()
    await asyncio.gather(*tasks)
    assert calls == 2
    assert not cleanup._cap_running


async def test_a_failing_pass_does_not_block_later_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken() -> tuple[int, int]:
        raise OSError("invented disk error")

    monkeypatch.setattr(cleanup, "prune_work_dirs", broken)
    event = events.Event(type=events.EventType.JOB_FAILED, data={})
    with pytest.raises(OSError, match="invented disk error"):
        await cleanup.on_job_ended(event)
    assert not cleanup._cap_running

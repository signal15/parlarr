"""Scheduler and scheduled-task registry (01-architecture.md section 2.3, PR-09 acceptance 8)."""

from datetime import timedelta

import pytest

from parlarr.core import events
from parlarr.db.models.jobs import ScheduledTask
from parlarr.db.session import session_scope
from parlarr.jobs import maintenance, payloads, queue, registry, scheduler
from parlarr.jobs.payloads import JobType, Priority
from tests.plugins.jobs import (
    Clock,
    EventLog,
    Gate,
    JobRunner,
    job_count,
    job_row,
    make_job,
    wait_status,
    wait_until,
)

pytestmark = pytest.mark.anyio


async def task_row(name: str) -> ScheduledTask:
    async with session_scope() as session:
        row = await session.get(ScheduledTask, name)
    assert row is not None
    return row


async def test_tasks_run_at_their_interval_never_twice_at_once(
    job_runner: JobRunner, clock: Clock
) -> None:
    """Acceptance 8: due at the interval; a run still active is not started again."""
    gate = Gate()
    registry.register(JobType.BACKUP, gate)
    scheduler.register_task("backup", JobType.BACKUP, title="Back up", interval_minutes=60)
    assert await scheduler.tick() == 0  # first run one interval after registration
    row = await task_row("backup")
    assert row.next_run_at == clock.now + timedelta(minutes=60) and row.enabled
    clock.advance(3600)
    assert await scheduler.tick() == 1
    clock.advance(3600)
    assert await scheduler.tick() == 1  # due again while the first run is still active ...
    assert await job_count() == 1  # ... but deduped on task:backup
    gate.release.set()
    job = await wait_status(gate.started[0], "completed")
    assert job.requested_by == "schedule" and job.priority == Priority.LOW
    assert job.payload == {"manual": False}


async def test_run_now_enqueues_immediately(job_runner: JobRunner, clock: Clock) -> None:
    scheduler.register_task(
        "update_check", JobType.UPDATE_CHECK, title="Check for updates", interval_minutes=1440
    )
    ref = await scheduler.run_task_now("update_check")
    assert ref.created
    job = await job_row(ref.id)
    assert (job.requested_by, job.priority, job.payload) == ("ui", Priority.HIGH, {"manual": True})
    assert (await scheduler.run_task_now("update_check")).id == ref.id  # still queued: deduped
    row = await task_row("update_check")
    assert row.next_run_at == clock.now + timedelta(minutes=1440)


async def test_disabled_task_is_not_enqueued_and_update_reschedules(
    job_db: None, clock: Clock
) -> None:
    scheduler.register_task("backup", JobType.BACKUP, title="Back up", interval_minutes=60)
    await scheduler.update_task("backup", interval_minutes=30, enabled=False)
    row = await task_row("backup")
    assert (row.interval_minutes, row.enabled) == (30, False)
    assert row.next_run_at == clock.now + timedelta(minutes=30)
    clock.advance(7200)
    assert await scheduler.tick() == 0
    await scheduler.update_task("backup", interval_minutes=30, enabled=True)
    clock.advance(1800)
    assert await scheduler.tick() == 1


async def test_payloads_per_task_job_type(job_db: None) -> None:
    scheduler.register_task("sync", JobType.LIBRARY_SYNC, title="Sync", interval_minutes=360)
    scheduler.register_task("auto", JobType.AUTO_GENERATE, title="Auto", interval_minutes=1440)
    sync = await job_row((await scheduler.run_task_now("sync")).id)
    auto = await job_row((await scheduler.run_task_now("auto")).id)
    assert sync.payload == {
        "connection_id": None,
        "full": False,
        "series_arr_id": None,
        "movie_arr_id": None,
    }
    assert auto.payload["trigger"] == "manual"


async def test_unknown_task_is_not_found(job_db: None) -> None:
    from parlarr.core.errors import NotFound

    with pytest.raises(NotFound):
        await scheduler.run_task_now("nope")
    with pytest.raises(NotFound):
        await scheduler.update_task("nope", interval_minutes=10, enabled=True)


async def test_task_events_and_last_run_columns(job_runner: JobRunner) -> None:
    await scheduler.start()
    try:
        log = EventLog(events.EventType.TASK_STARTED, events.EventType.TASK_FINISHED)
        gate = Gate()
        registry.register(JobType.BACKUP, gate)
        scheduler.register_task("backup", JobType.BACKUP, title="Back up", interval_minutes=60)
        ref = await scheduler.run_task_now("backup")
        await log.wait(events.EventType.TASK_STARTED)
        assert log.of(events.EventType.TASK_STARTED) == [
            {"name": "backup", "jobId": ref.id, "status": "running"}
        ]
        gate.release.set()
        await log.wait(events.EventType.TASK_FINISHED)
        assert log.of(events.EventType.TASK_FINISHED) == [
            {"name": "backup", "jobId": ref.id, "status": "completed"}
        ]
        row = await task_row("backup")
        job = await job_row(ref.id)
        assert (row.last_job_id, row.last_status) == (ref.id, "completed")
        assert (row.last_started_at, row.last_finished_at) == (job.started_at, job.finished_at)
        log.close()
    finally:
        await scheduler.stop()


async def test_instant_task_runs_record_start_and_finish_in_order(job_db: None) -> None:
    """A run that ends at once publishes its running and terminal job.updated back to back; the
    terminal handler must not overtake the running one (task.started then task.finished for each
    run, last_status completed)."""
    await scheduler.start()
    try:
        log = EventLog(events.EventType.TASK_STARTED, events.EventType.TASK_FINISHED)
        scheduler.register_task("backup", JobType.BACKUP, title="Back up", interval_minutes=60)
        await scheduler.ensure_rows()
        ids = []
        for n in range(10):
            job = await make_job(
                "running", type="backup", started_at=payloads.now(), active_key=f"{n:064d}"
            )
            queue.publish(job)
            job.status, job.finished_at = "completed", payloads.now()
            queue.publish(job)  # no await in between: both handlers start together
            ids.append(job.id)
        await log.wait(events.EventType.TASK_FINISHED, count=10)
        order = [(e.type, e.data["jobId"]) for e in log.seen]
        assert order == [
            (kind, job_id)
            for job_id in ids
            for kind in (events.EventType.TASK_STARTED, events.EventType.TASK_FINISHED)
        ]
        row = await task_row("backup")
        assert (row.last_job_id, row.last_status) == (ids[-1], "completed")
        assert row.last_finished_at is not None
        log.close()
    finally:
        await scheduler.stop()


async def test_maintenance_registers_cleanup_every_six_hours(job_db: None) -> None:
    maintenance.register()
    assert registry.has_handler(JobType.CLEANUP)
    info = scheduler.tasks()["cleanup"]
    assert (info.job_type, info.interval_minutes, info.enabled) == (JobType.CLEANUP, 360, True)


async def test_scheduler_loop_enqueues_due_tasks(
    job_db: None, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scheduler, "TICK_S", 0.01)
    scheduler.register_task("backup", JobType.BACKUP, title="Back up", interval_minutes=5)
    await scheduler.ensure_rows()
    clock.advance(301)
    await scheduler.start()
    try:
        await wait_until(_one_job)
    finally:
        await scheduler.stop()


async def _one_job() -> bool:
    return await job_count() == 1

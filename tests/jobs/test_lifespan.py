"""The job system inside the app lifespan: graceful shutdown returns running jobs to the queue
and the next start resumes them (01-architecture.md sections 2.1 and 2.2)."""

import asyncio

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from parlarr.api import lifespan
from parlarr.core import events
from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import Job
from parlarr.jobs import queue
from parlarr.jobs.payloads import JobType, RequestedBy, TaskPayload
from parlarr.library import jobs as library_jobs
from parlarr.library import recommend
from tests.plugins.app import running_app
from tests.plugins.jobs import Gate, make_job, wait_status, wait_until

pytestmark = pytest.mark.anyio


async def test_shutdown_requeues_running_job_and_restart_completes_it(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = Gate()
    # Every job type has a start-up handler since PR-17: the lifespan registers the gate instead.
    monkeypatch.setattr(library_jobs, "run_recommendations_refresh", gate)

    async def started_once() -> bool:
        return len(gate.started) == 1

    async with running_app():
        ref = await queue.enqueue(
            JobType.RECOMMENDATIONS_REFRESH,
            TaskPayload(),
            title="Refresh",
            requested_by=RequestedBy.UI,
        )
        await wait_until(started_once)
    async with engine.connect() as connection:
        row = (await connection.execute(sa.select(Job.status, Job.attempt))).one()
    assert tuple(row) == ("queued", 0)  # stopped at a checkpoint, state intact
    gate.release.set()
    async with running_app():
        job = await wait_status(ref.id, "completed")
    assert gate.started == [ref.id, ref.id] and job.attempt == 0
    async with engine.connect() as connection:
        ids = (await connection.scalars(sa.select(Job.id).order_by(Job.id))).all()
    assert ids == [ref.id]  # no start-up or follow-up job, not even a queued one (issue #159)


async def test_refresh_triggers_start_each_test_with_nothing_requested() -> None:
    """Issue #159: a refresh an earlier test requested but never ran left ``_requested`` above
    ``_covered``, so the restart test's completed refresh enqueued another one (job id 2). The
    job isolation fixture resets the counters for every test."""
    assert (recommend._requested, recommend._covered, recommend._after_sync) == (0, 0, False)


async def test_start_up_recovers_jobs_left_running_by_a_crash(
    engine: AsyncEngine, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running_app():
        crashed = await make_job("running", type="recommendations_refresh", active_key="x" * 64)
    gate = Gate()
    gate.release.set()
    monkeypatch.setattr(library_jobs, "run_recommendations_refresh", gate)
    async with running_app():
        await wait_status(crashed.id, "completed")
    assert "requeued 1 job(s)" in caplog.text


class _JobDone(CamelModel):
    job: dict[str, str]


async def _debounced() -> bool:
    """A debounced refresh is waiting."""
    return bool(recommend._pending)


async def test_shutdown_leaves_no_task_behind(db_url: str) -> None:
    """Issue #82: event handler tasks outlived the app, were cancelled mid-query when the test's
    event loop closed, and the loop never finished closing. Shutdown now cancels and awaits
    them before the engine goes."""
    started = asyncio.Event()

    async def stuck(event: events.Event) -> None:
        started.set()
        await asyncio.Event().wait()

    before = asyncio.all_tasks()  # this test's own task and anyio's runner task
    async with running_app():
        unsubscribe = events.bus.on(events.EventType.SETTINGS_UPDATED, stuck)
        try:
            await make_job("running", type="probe", lane="probe")  # one left: debounce (#95)
            events.bus.publish(events.EventType.JOB_COMPLETED, _JobDone(job={"type": "probe"}))
            events.bus.publish(
                events.EventType.SETTINGS_UPDATED, events.SettingsUpdated(section="none")
            )
            await asyncio.wait_for(started.wait(), 5)
            await wait_until(_debounced)  # the probe handler queries the jobs first
        finally:
            unsubscribe()
    assert not recommend._pending
    assert not events.bus._tasks
    assert asyncio.all_tasks() <= before


async def test_shutdown_over_budget_leaves_no_task_behind(
    db_url: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job that ignores its checkpoints uses up the shutdown budget in workers.stop; the steps
    after the budget still cancel and await the running event handlers and the debounced
    refresh before the engine goes (review of PR #84)."""
    monkeypatch.setattr(lifespan, "SHUTDOWN_BUDGET_S", 0.3)  # instead of waiting 6 s
    gate = Gate(checkpoints=False)
    monkeypatch.setattr(library_jobs, "run_recommendations_refresh", gate)
    started = asyncio.Event()

    async def stuck(event: events.Event) -> None:
        started.set()
        await asyncio.Event().wait()

    async def job_started() -> bool:
        return len(gate.started) == 1

    before = asyncio.all_tasks()
    async with running_app():
        unsubscribe = events.bus.on(events.EventType.SETTINGS_UPDATED, stuck)
        try:
            await queue.enqueue(
                JobType.RECOMMENDATIONS_REFRESH,
                TaskPayload(),
                title="Refresh",
                requested_by=RequestedBy.UI,
            )
            await wait_until(job_started)
            await make_job("running", type="probe", lane="probe")  # one left: debounce (#95)
            events.bus.publish(events.EventType.JOB_COMPLETED, _JobDone(job={"type": "probe"}))
            events.bus.publish(
                events.EventType.SETTINGS_UPDATED, events.SettingsUpdated(section="none")
            )
            await asyncio.wait_for(started.wait(), 5)
            await wait_until(_debounced)  # the probe handler queries the jobs first
        finally:
            unsubscribe()
    assert "shutdown exceeded" in caplog.text
    assert not recommend._pending
    assert not events.bus._tasks
    assert asyncio.all_tasks() <= before

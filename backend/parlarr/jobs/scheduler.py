"""Scheduled tasks and the budget window check (01-architecture.md sections 2.3 and 4.10).

Tasks are registered at start-up; their interval, enabled flag and last run persist in
``scheduled_tasks``. Every ``TICK_S`` the loop enqueues the due tasks as ``system`` lane jobs with
the dedupe key ``task:<name>``, so a task never runs twice at once. Once a minute it also runs
``budget_window``, which resumes budget-paused jobs whose day or month has ended (an in-process
check, not a scheduled task). A change of the ``budgets`` settings runs ``budget_recheck``,
which resumes the budget-paused jobs that fit under the new caps, and a change of a section a
task names in ``rerun_on`` runs that task at once.
"""

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import Job, ScheduledTask
from parlarr.db.session import dialect_insert, session_scope
from parlarr.jobs import costs, payloads, queue
from parlarr.jobs.payloads import (
    JOB_TYPES,
    TERMINAL,
    AutoGeneratePayload,
    JobStatus,
    JobType,
    PauseReason,
    Priority,
    RequestedBy,
    TaskPayload,
)
from parlarr.settings.sections.budgets import BudgetsSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

TICK_S = 30.0
BUDGET_WINDOW_S = 60.0


@dataclass(frozen=True)
class TaskInfo:
    name: str
    job_type: JobType
    title: str
    interval_minutes: int
    enabled: bool
    first_run_minutes: int | None = None  # None: the first run is one interval after start-up
    jitter_minutes: int = 0  # each next run is up to this much later than one interval
    rerun_on: tuple[str, ...] = ()  # settings sections whose save runs the task at once


_tasks: dict[str, TaskInfo] = {}
_loop: asyncio.Task[None] | None = None
_lock: asyncio.Lock | None = None  # created by start() on the running loop
_unsubscribe: list[Callable[[], None]] = []


def register_task(
    name: str,
    job_type: JobType,
    *,
    title: str,
    interval_minutes: int,
    enabled: bool = True,
    first_run_minutes: int | None = None,
    jitter_minutes: int = 0,
    rerun_on: tuple[str, ...] = (),
) -> None:
    """Register a task; the interval and enabled flag are defaults the user can change."""
    _tasks[name] = TaskInfo(
        name,
        job_type,
        title,
        interval_minutes,
        enabled,
        first_run_minutes,
        jitter_minutes,
        rerun_on,
    )


def tasks() -> dict[str, TaskInfo]:
    return dict(_tasks)


def _task_for(job_type: str) -> TaskInfo | None:
    """The task whose runs are jobs of this type (each task has its own job type, section
    2.3), so a run started by "run now" or elsewhere counts as the task's last run."""
    return next((t for t in _tasks.values() if t.job_type == job_type), None)


async def ensure_rows() -> None:
    """Create a ``scheduled_tasks`` row for each registered task that has none. The first run
    is ``first_run_minutes``, else one interval, after the row is created. The scheduler tick
    and the tasks API both call this: a row another caller created meanwhile is left as it is
    (issue #160)."""
    async with session_scope() as session:
        existing = set(await session.scalars(sa.select(ScheduledTask.name)))
        missing = [
            {
                "name": info.name,
                "interval_minutes": info.interval_minutes,
                "enabled": info.enabled,
                "next_run_at": payloads.now()
                + timedelta(minutes=info.first_run_minutes or info.interval_minutes),
            }
            for info in _tasks.values()
            if info.name not in existing
        ]
        if missing:  # no write (and no SQLite write lock) on the usual tick
            insert = dialect_insert(session, ScheduledTask).values(missing)
            await session.execute(insert.on_conflict_do_nothing(index_elements=["name"]))


def _payload(job_type: JobType, manual: bool) -> CamelModel:
    model = JOB_TYPES[job_type][1]
    if model is AutoGeneratePayload:
        return AutoGeneratePayload(trigger="manual" if manual else "schedule")
    if model is TaskPayload:
        return TaskPayload(manual=manual)
    return model()  # LibrarySyncPayload(): incremental sync of every connection


async def _enqueue(info: TaskInfo, *, manual: bool) -> queue.JobRef:
    ref = await queue.enqueue(
        info.job_type,
        _payload(info.job_type, manual),
        title=info.title,
        requested_by=RequestedBy.UI if manual else RequestedBy.SCHEDULE,
        priority=Priority.HIGH if manual else Priority.LOW,
        dedupe_key=f"task:{info.name}",
    )
    async with session_scope() as session:
        row = await session.get(ScheduledTask, info.name)
        if row is not None:
            jitter_s = secrets.randbelow(info.jitter_minutes * 60 + 1)
            row.next_run_at = payloads.now() + timedelta(
                minutes=row.interval_minutes, seconds=jitter_s
            )
    return ref


async def run_task_now(name: str) -> queue.JobRef:
    """Enqueue the task immediately (an already active run is returned with
    ``created=false``)."""
    info = _tasks.get(name)
    if info is None:
        raise NotFound(f"scheduled task {name!r} does not exist")
    await ensure_rows()
    return await _enqueue(info, manual=True)


async def update_task(name: str, *, interval_minutes: int, enabled: bool) -> ScheduledTask:
    """Change a task's interval or enabled flag; the next run is one interval after the last
    start (or from now if it never ran)."""
    await ensure_rows()
    async with session_scope() as session:
        row = await session.get(ScheduledTask, name) if name in _tasks else None
        if row is None:
            raise NotFound(f"scheduled task {name!r} does not exist")
        row.interval_minutes, row.enabled = interval_minutes, enabled
        base = row.last_started_at or payloads.now()
        row.next_run_at = base + timedelta(minutes=interval_minutes)
    return row


async def tick() -> int:
    """Enqueue every enabled task that is due; returns how many were enqueued."""
    await ensure_rows()
    async with session_scope() as session:
        due = list(
            await session.scalars(
                sa.select(ScheduledTask.name).where(
                    ScheduledTask.name.in_(list(_tasks)),
                    ScheduledTask.enabled.is_(True),
                    ScheduledTask.next_run_at <= payloads.now(),
                )
            )
        )
    for name in due:
        await _enqueue(_tasks[name], manual=False)
    return len(due)


async def budget_window() -> int:
    """Requeue jobs paused by the daily or monthly cap once their window has ended (their
    ``not_before``), if ``budgets.auto_resume`` is on. Returns how many were resumed."""
    if not get_service().get_cached(BudgetsSettings).auto_resume:
        return 0
    async with session_scope() as session:
        ids = list(
            await session.scalars(
                sa.select(Job.id).where(
                    Job.status == JobStatus.PAUSED,
                    Job.pause_reason.in_([PauseReason.BUDGET_DAILY, PauseReason.BUDGET_MONTHLY]),
                    Job.not_before <= payloads.now(),
                )
            )
        )
    resumed = 0
    for job_id in ids:
        job = await queue.transition(
            job_id, (JobStatus.PAUSED,), status=JobStatus.QUEUED, pause_reason=None, not_before=None
        )
        resumed += job is not None
    return resumed


async def budget_recheck() -> int:
    """The budget settings changed: requeue the jobs paused by the daily or monthly cap whose
    refused estimate now fits under every cap (``CostService.fits``). With ``auto_resume`` off,
    a job whose window has already ended keeps waiting for the user. Returns how many were
    resumed."""
    query = sa.select(Job.id).where(
        Job.status == JobStatus.PAUSED,
        Job.pause_reason.in_([PauseReason.BUDGET_DAILY, PauseReason.BUDGET_MONTHLY]),
    )
    if not get_service().get_cached(BudgetsSettings).auto_resume:
        query = query.where(Job.not_before > payloads.now())
    async with session_scope() as session:
        ids = list(await session.scalars(query.order_by(Job.priority.desc(), Job.id)))
    resumed = 0
    # ponytail: each job is checked on its own, so two jobs that fit only one at a time both
    # resume and the second pauses again at its first budget check.
    for job_id in ids:
        if await costs.service.fits(job_id):
            job = await queue.transition(
                job_id,
                (JobStatus.PAUSED,),
                status=JobStatus.QUEUED,
                pause_reason=None,
                not_before=None,
            )
            resumed += job is not None
    return resumed


async def _on_settings_updated(event: events.Event) -> None:
    section = event.data.get("section")
    if section == "budgets":
        resumed = await budget_recheck()
        if resumed:
            log.info("budget settings changed: %d paused job(s) resumed", resumed)
    for info in list(_tasks.values()):
        if section in info.rerun_on:
            await run_task_now(info.name)


async def _on_job_updated(event: events.Event) -> None:
    """Record task runs (``last_*`` columns) and publish ``task.started``/``task.finished``.

    The bus runs one task per event, so the handlers are serialised (``asyncio.Lock`` wakes
    waiters in order): the terminal update of a fast job must see the start already recorded.
    """
    job = events.JobSummary.model_validate(event.data["job"])
    info = _task_for(job.type)
    if info is None or _lock is None:
        return
    async with _lock:
        await _record_run(info, job)


async def _record_run(info: TaskInfo, job: events.JobSummary) -> None:
    started = job.status == JobStatus.RUNNING
    async with session_scope() as session:
        row = await session.get(ScheduledTask, info.name)
        if row is None:
            return
        if started and not (row.last_job_id == job.id and row.last_status == JobStatus.RUNNING):
            row.last_job_id, row.last_status = job.id, JobStatus.RUNNING
            row.last_started_at, row.last_finished_at = job.started_at, None
            kind = events.EventType.TASK_STARTED
        elif job.status in TERMINAL and row.last_job_id == job.id:
            row.last_status, row.last_finished_at = job.status, job.finished_at
            kind = events.EventType.TASK_FINISHED
        else:
            return
    events.bus.publish(kind, events.TaskEvent(name=info.name, job_id=job.id, status=job.status))


async def _run() -> None:
    loop = asyncio.get_running_loop()
    last_budget_check = float("-inf")
    while True:
        try:
            await tick()
            if loop.time() - last_budget_check >= BUDGET_WINDOW_S:
                last_budget_check = loop.time()
                await budget_window()
                await queue.fail_stale_inline()  # CLI runs whose process died
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(TICK_S)


async def start() -> None:
    global _loop, _lock
    _lock = asyncio.Lock()
    await ensure_rows()
    _unsubscribe.append(events.bus.on(events.EventType.JOB_UPDATED, _on_job_updated))
    _unsubscribe.append(events.bus.on(events.EventType.SETTINGS_UPDATED, _on_settings_updated))
    _loop = asyncio.create_task(_run(), name="jobs-scheduler")


async def stop() -> None:
    global _loop
    for unsubscribe in _unsubscribe:
        unsubscribe()
    _unsubscribe.clear()
    if _loop is not None:
        _loop.cancel()
        await asyncio.gather(_loop, return_exceptions=True)
        _loop = None

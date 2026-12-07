"""Worker lanes: one dispatcher per lane claims queued jobs and runs each in its own task
(brief D6, 01-architecture.md sections 2.2, 2.3, 4.2, 4.7 and 4.8).

Lanes: ``media`` (``jobs.max_concurrent_jobs``) runs ``generate``, ``probe``
(``jobs.probe_workers``) runs ``probe``, ``system`` (one at a time) runs everything else, so a
flood of probes or a long library sync never delays generation.
"""

import asyncio
import contextlib
import logging
import shutil
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Literal

import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import ParlarrError
from parlarr.core.logging import log_context
from parlarr.core.redact import redact
from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.jobs import context, costs, payloads, queue, registry, resources
from parlarr.jobs.context import (
    BudgetPaused,
    JobCancelled,
    JobPauseRequested,
    ShutdownRequested,
    WorkerContext,
)
from parlarr.jobs.costs import day_window, month_window
from parlarr.jobs.maintenance import cleanup, model_check
from parlarr.jobs.payloads import JobStatus, JobType, Lane, PauseReason
from parlarr.settings.sections.jobs import JobsSettings
from parlarr.settings.service import get_service
from parlarr.translate.base import ModelUnavailable

log = logging.getLogger(__name__)

DISPATCH_POLL_S = 5.0  # re-check the queue at least this often (for `not_before`)
# Running handlers get this long to reach a checkpoint at shutdown (inside the lifespan's 6 s
# budget, which also covers the WebSocket shutdown and the cancellation of stragglers).
SHUTDOWN_GRACE_S = 5.0
# CLI runs refresh jobs.updated_at this often and pick up cancel and pause requests made through
# the API of another process (queue.INLINE_STALE_S is the limit for a dead CLI).
HEARTBEAT_S = 10.0
# Running handlers' ETA is refreshed this often (ctx.tick writes it at most every 2 s), so it
# counts down during one long request that reports no progress (issue #174).
ETA_REFRESH_S = 1.0

DISPATCH_STOP_S = 1.0  # shutdown: a dispatcher finishes its claim in this time or is cancelled

_dispatchers: list[asyncio.Task[None]] = []
_stopping: set[Lane] = set()  # lanes whose dispatcher is told to return
_running: dict[Lane, set[asyncio.Task[Any]]] = {}
_unsubscribe: list[Callable[[], None]] = []


def _settings() -> JobsSettings:
    return get_service().get_cached(JobsSettings)


def capacity(lane: Lane) -> int:
    settings = _settings()
    return {Lane.MEDIA: settings.max_concurrent_jobs, Lane.PROBE: settings.probe_workers}.get(
        lane, 1
    )


async def start() -> None:
    """Size the resource limiters and start one dispatcher per lane."""
    resources.configure(_settings())
    _stopping.clear()
    for lane in Lane:
        registry._wake[lane] = asyncio.Event()
        _running[lane] = set()
        _dispatchers.append(asyncio.create_task(_dispatch(lane), name=f"jobs-{lane}"))
    _unsubscribe.append(events.bus.on(events.EventType.SETTINGS_UPDATED, _on_settings_updated))
    # A failed or cancelled job keeps its work dir: apply the work-dir limits at once (#120).
    for ended in (events.EventType.JOB_FAILED, events.EventType.JOB_CANCELLED):
        _unsubscribe.append(events.bus.on(ended, cleanup.on_job_ended))


async def stop(grace: float = SHUTDOWN_GRACE_S) -> None:
    """Stop claiming; ask running handlers to stop at a checkpoint (their jobs go back to
    ``queued``); after ``grace`` cancel the rest, which crash recovery requeues at the next
    start (section 2.2)."""
    for unsubscribe in _unsubscribe:
        unsubscribe()
    _unsubscribe.clear()
    # Dispatchers return at the next loop instead of being cancelled in the middle of a claim:
    # a claim cancelled mid-write can keep the SQLite write lock until it is garbage collected,
    # which stalls the running jobs' writes for the 5 s busy timeout (issue #82).
    _stopping.update(Lane)
    for lane in Lane:
        registry.wake(lane)
    if _dispatchers:
        _, stuck = await asyncio.wait(_dispatchers, timeout=DISPATCH_STOP_S)
        for task in stuck:
            task.cancel()
    await asyncio.gather(*_dispatchers, return_exceptions=True)
    _dispatchers.clear()
    registry._wake.clear()
    for ctx in context.RUNNING.values():
        ctx.shutdown_requested = True
    tasks = {task for lane_tasks in _running.values() for task in lane_tasks}
    _running.clear()
    if not tasks:
        return
    try:
        _, pending = await asyncio.wait(tasks, timeout=grace)
    finally:
        pending = {task for task in tasks if not task.done()}
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if pending:
        log.warning("%d job(s) did not stop in time; they resume at the next start", len(pending))


async def _on_settings_updated(event: events.Event) -> None:
    if event.data.get("section") == "jobs":
        resources.resize(_settings())
        for lane in Lane:
            registry.wake(lane)  # a lane may have grown


async def _dispatch(lane: Lane) -> None:
    wake = registry._wake[lane]
    running = _running[lane]
    while lane not in _stopping:
        wake.clear()  # before claiming: a wake-up during the claims is not lost
        try:
            while len(running) < capacity(lane) and lane not in _stopping:
                job = await queue.claim(lane, registry.types_for(lane))
                if job is None:
                    break
                task = asyncio.create_task(execute(job), name=f"job-{job.id}")
                running.add(task)
                task.add_done_callback(running.discard)
                task.add_done_callback(lambda _: wake.set())
        except Exception:
            log.exception("the %s lane could not claim a job", lane)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.wait(), DISPATCH_POLL_S)


def _failure(ctx: WorkerContext, exc: Exception) -> dict[str, Any]:
    """Transient (``retryable``) errors go back to the queue with a delay until
    ``max_attempts``; anything else fails the job (section 4.8)."""
    code = getattr(exc, "code", None)
    code = code if isinstance(code, str) and code else ParlarrError.code
    message = redact(str(exc)) or type(exc).__name__
    values: dict[str, Any] = {"error_code": code, "error_message": message}
    if getattr(exc, "retryable", False) is True:
        values["attempt"] = attempt = ctx.attempt + 1
        if attempt < ctx.max_attempts:
            delays = _settings().retry_delays_s
            delay = delays[min(attempt, len(delays)) - 1]
            log.warning("job %s failed (%s), retry %d in %d s", ctx.job_id, code, attempt, delay)
            return values | {
                "status": JobStatus.QUEUED,
                "not_before": payloads.now() + timedelta(seconds=delay),
            }
    log.error("job %s failed: %s", ctx.job_id, code, exc_info=code == ParlarrError.code)
    return values | queue.terminal_values(JobStatus.FAILED)


_CAP_SCOPES: dict[PauseReason, Literal["job", "daily", "monthly", "price_unknown"]] = {
    PauseReason.BUDGET_JOB: "job",
    PauseReason.BUDGET_DAILY: "daily",
    PauseReason.BUDGET_MONTHLY: "monthly",
    PauseReason.PRICE_UNKNOWN: "price_unknown",
}


def _budget_pause(exc: BudgetPaused) -> dict[str, Any]:
    """Daily and monthly pauses carry the end of their window in ``not_before``: the
    scheduler's ``budget_window`` check resumes them from then on (section 4.10). A
    ``price_unknown`` pause names the model in the progress message."""
    values: dict[str, Any] = {"status": JobStatus.PAUSED, "pause_reason": exc.reason}
    if exc.reason is PauseReason.PRICE_UNKNOWN and exc.model:
        values["progress_message"] = f"No price for {exc.model} in the price table"
    if exc.reason is PauseReason.BUDGET_DAILY:
        values["not_before"] = day_window(payloads.now())[1]
    elif exc.reason is PauseReason.BUDGET_MONTHLY:
        values["not_before"] = month_window(payloads.now())[1]
    return values


def _cap_reached(job: Job, exc: BudgetPaused) -> events.BudgetCapReached:
    decision = exc.decision
    return events.BudgetCapReached(
        scope=_CAP_SCOPES[exc.reason],
        limit_usd=decision.limit_usd if decision else None,
        spent_usd=decision.spent_usd if decision else 0.0,
        estimate_usd=decision.estimate_usd if decision else None,
        job_id=job.id,
        job_title=job.title,
        model=exc.model if exc.reason is PauseReason.PRICE_UNKNOWN else None,
    )


async def _signals(ctx: WorkerContext, *, heartbeat: bool = False) -> None:
    """Apply the cancel and pause flags stored on the job row to the context; with
    ``heartbeat`` also refresh ``updated_at`` (CLI runs)."""
    async with session_scope() as session:
        if heartbeat:
            query: Any = (
                sa.update(Job)
                .where(Job.id == ctx.job_id)
                .values(updated_at=payloads.now())
                .returning(Job.cancel_requested, Job.pause_requested)
            )
        else:
            query = sa.select(Job.cancel_requested, Job.pause_requested).where(Job.id == ctx.job_id)
        row = (await session.execute(query)).one_or_none()
    if row is None:
        return
    cancel, pause = row
    if cancel and not ctx.cancel_requested:
        ctx.request_cancel(_settings().cancel_grace_s)
    if heartbeat:
        ctx.pause_requested = pause  # resume through the API clears it
    elif pause:
        ctx.pause_requested = True


async def _heartbeat(ctx: WorkerContext) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_S)
        try:
            await _signals(ctx, heartbeat=True)
        except Exception:
            log.warning("job %s heartbeat failed", ctx.job_id, exc_info=True)


async def _refresh(ctx: WorkerContext, stop: asyncio.Event) -> None:
    """``ctx.tick`` every ``ETA_REFRESH_S`` until ``stop`` is set. Stopped through ``stop`` and
    awaited, never cancelled in the middle of a write (issue #82)."""
    while True:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), ETA_REFRESH_S)
        if stop.is_set():
            return
        try:
            await ctx.tick()
        except Exception:
            log.warning("job %s ETA refresh failed", ctx.job_id, exc_info=True)


async def _drop_work_dir(_session: Any, job: Job) -> None:
    """``then`` hook of the completed transition: the finished job's work dir goes."""
    await asyncio.to_thread(shutil.rmtree, context.work_dir_of(job.id), ignore_errors=True)


async def execute(
    job: Job,
    *,
    on_progress: Callable[[events.JobProgress], None] | None = None,
    inline: bool = False,
) -> Job:
    """Run the handler of a job that is already ``running`` and record the outcome."""
    ctx = WorkerContext(job, on_progress=on_progress)
    ctx.task = asyncio.current_task()
    ctx.cancel_task_cancels_job = inline
    context.RUNNING[job.id] = ctx
    handler = registry.get_handler(JobType(job.type))
    budget: BudgetPaused | None = None
    gone: ModelUnavailable | None = None
    values: dict[str, Any]
    heartbeat: asyncio.Task[None] | None = None
    refresh: asyncio.Task[None] | None = None
    stop_refresh = asyncio.Event()
    with log_context(job_id=job.id):
        try:
            try:
                # A cancel or pause between the claim and the registration above found no
                # context: read the flags again now that the queue API can find this one.
                await _signals(ctx)
                if inline:
                    heartbeat = asyncio.create_task(_heartbeat(ctx), name=f"job-{job.id}-beat")
                if handler is None:
                    raise ParlarrError(f"no handler for {job.type} jobs", code="no_handler")
                refresh = asyncio.create_task(_refresh(ctx, stop_refresh), name=f"job-{job.id}-eta")
                await ctx.checkpoint()
                result = await handler(ctx)
            finally:
                if heartbeat is not None:
                    heartbeat.cancel()
                ctx.close()
                if refresh is not None:
                    stop_refresh.set()
                    await asyncio.shield(refresh)
        except JobCancelled:
            values = queue.terminal_values(JobStatus.CANCELLED)
        except JobPauseRequested:
            values = {
                "status": JobStatus.PAUSED,
                "pause_reason": PauseReason.USER,
                "pause_requested": False,
            }
        except ShutdownRequested:
            values = {"status": JobStatus.QUEUED, "eta_s": None}
        except BudgetPaused as exc:
            budget = exc
            values = _budget_pause(exc)
        except ModelUnavailable as exc:  # pause, not fail: the user chooses another model
            gone = exc
            values = {
                "status": JobStatus.PAUSED,
                "pause_reason": PauseReason.MODEL_UNAVAILABLE,
                "error_code": exc.code,
                "error_message": str(exc),
            }
        except asyncio.CancelledError:
            if not ctx.cancel_task_cancels_job:
                raise  # shutdown: the job stays `running` and is recovered at the next start
            if (task := asyncio.current_task()) is not None:
                task.uncancel()
            values = queue.terminal_values(JobStatus.CANCELLED)
        except Exception as exc:
            values = _failure(ctx, exc)
        else:
            values = queue.terminal_values(JobStatus.COMPLETED) | {
                "progress": 1.0,
                "result": None
                if result is None
                else result.model_dump(mode="json", by_alias=False),
                "error_code": None,
                "error_message": None,
            }
        finally:
            context.RUNNING.pop(job.id, None)
        # Every outcome but completion leaves the interrupted stage and batch rows pending.
        # A completion removes the work dir inside the transition, before the commit, so nobody (a
        # poller, an event subscriber, a test) can observe "completed" with the dir still on disk.
        # The hook runs only when the conditional UPDATE matched: if the job left `running` under
        # us (fail_stale_inline, a cancel), it keeps its dir and a retry resumes from it.
        reset = _drop_work_dir if values["status"] == JobStatus.COMPLETED else queue.reset_units_of
        final = await queue.transition(
            job.id, (JobStatus.RUNNING,), reset, **(ctx.state_values() | values)
        )
    if final is None:  # removed or changed under us; report what is stored
        return job
    if gone is not None:
        await model_check.on_model_gone(gone.model)
    if budget is not None:
        if (resumed := await _recheck_budget_pause(final)) is not None:
            return resumed
        events.bus.publish(events.EventType.BUDGET_CAP_REACHED, _cap_reached(final, budget))
    return final


async def _recheck_budget_pause(job: Job) -> Job | None:
    """The cap refused the estimate before the handler unwound; a budgets save in between found
    no paused row for ``scheduler.budget_recheck``. Check once more against the current caps and
    requeue the job when the refused estimate fits now (None: it stays paused)."""
    if job.pause_reason not in (PauseReason.BUDGET_DAILY, PauseReason.BUDGET_MONTHLY):
        return None
    if not await costs.service.fits(job.id):
        return None
    return await queue.transition(
        job.id, (JobStatus.PAUSED,), status=JobStatus.QUEUED, pause_reason=None, not_before=None
    )

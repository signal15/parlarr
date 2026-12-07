"""The DB-backed job queue (02-contracts.md section 8.3, 01-architecture.md section 4).

The ``jobs`` table is the source of truth. Every status change is one conditional
``UPDATE ... WHERE status IN (...)`` (so concurrent callers cannot both win), runs in its own short
transaction and publishes ``job.updated`` (plus the terminal event) after the commit.
"""

import asyncio
import hashlib
import shutil
from collections.abc import Awaitable, Callable, Collection
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.errors import Conflict, NotFound, ParlarrError
from parlarr.core.models import CamelModel
from parlarr.db.base import UtcDateTime
from parlarr.db.models.jobs import BlocklistEntry, Job, JobBatch, JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import context, costs, payloads, registry, resources
from parlarr.jobs.payloads import (
    ACTIVE,
    JOB_TYPES,
    TERMINAL,
    GeneratePayload,
    JobStatus,
    JobType,
    Lane,
    PauseReason,
    Priority,
    RequestedBy,
)
from parlarr.settings import secrets
from parlarr.settings.sections.jobs import JobsSettings
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.service import get_service

CLAIM_CANDIDATES = 5  # candidates read per claim attempt
INLINE_STALE_S = 60.0  # a CLI job without a heartbeat for this long has lost its process
_TERMINAL_EVENTS = {
    JobStatus.COMPLETED: events.EventType.JOB_COMPLETED,
    JobStatus.FAILED: events.EventType.JOB_FAILED,
    JobStatus.CANCELLED: events.EventType.JOB_CANCELLED,
}


class JobRef(CamelModel):
    id: int
    created: bool  # False = an active duplicate was returned
    status: JobStatus


def summary(job: Job) -> events.JobSummary:
    return events.JobSummary(
        id=job.id,
        type=job.type,
        lane=job.lane,
        status=job.status,
        priority=job.priority,
        title=job.title,
        video_path=job.video_path,
        language=job.language,
        requested_by=job.requested_by,
        attempt=job.attempt,
        max_attempts=job.max_attempts,
        current_stage=job.current_stage,
        progress=job.progress,
        progress_message=job.progress_message,
        eta_seconds=job.eta_s,
        pause_reason=job.pause_reason,
        error_code=job.error_code,
        error_message=job.error_message,
        cost_usd=costs.to_usd(job.cost_microusd),
        input_tokens=job.input_tokens,
        output_tokens=job.output_tokens,
        cached_tokens=job.cached_tokens,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        not_before=job.not_before,
    )


def publish(job: Job) -> None:
    event = events.JobEvent(job=summary(job))
    events.bus.publish(events.EventType.JOB_UPDATED, event)
    terminal = _TERMINAL_EVENTS.get(JobStatus(job.status))
    if terminal is not None:
        events.bus.publish(terminal, event)


def terminal_values(status: JobStatus) -> dict[str, Any]:
    """Columns every move into a terminal state sets."""
    return {
        "status": status,
        "active_key": None,
        "finished_at": payloads.now(),
        "eta_s": None,
        "cancel_requested": False,
        "pause_requested": False,
    }


def _hash_key(key: str | None) -> str | None:
    return None if key is None else hashlib.sha256(key.encode()).hexdigest()


async def get_job(session: AsyncSession, job_id: int) -> Job:
    job = await session.get(Job, job_id)
    if job is None:
        raise NotFound(f"job {job_id} does not exist")
    return job


async def update_job(
    job_id: int,
    from_: Collection[JobStatus],
    then: Callable[[AsyncSession, Job], Awaitable[None]] | None = None,
    **values: Any,
) -> Job | None:
    """``UPDATE jobs SET values WHERE id = job_id AND status IN from_``; the updated row, or None
    when the job is not in one of those states. ``then`` runs in the same transaction."""
    async with session_scope() as session:
        job = await session.scalar(
            sa.update(Job)
            .where(Job.id == job_id, Job.status.in_(list(from_)))
            .values(updated_at=payloads.now(), **values)
            .returning(Job)
            .execution_options(populate_existing=True)
        )
        if job is not None and then is not None:
            await then(session, job)
    return job


async def transition(
    job_id: int,
    from_: Collection[JobStatus],
    then: Callable[[AsyncSession, Job], Awaitable[None]] | None = None,
    **values: Any,
) -> Job | None:
    """``update_job`` plus the job events after the commit (01-architecture.md section 4.2)."""
    job = await update_job(job_id, from_, then, **values)
    if job is not None:
        publish(job)
        if job.status == JobStatus.QUEUED:
            registry.wake(Lane(job.lane))
    return job


async def _conflict(job_id: int, action: str) -> Conflict:
    async with session_scope() as session:
        job = await get_job(session, job_id)
    return Conflict(f"cannot {action} job {job_id}: it is {job.status}")


async def _insert(
    job_type: JobType,
    payload: CamelModel,
    *,
    title: str,
    requested_by: RequestedBy,
    priority: int,
    video_path: str | None,
    language: str | None,
    dedupe_key: str | None,
    not_before: datetime | None,
    status: JobStatus = JobStatus.QUEUED,
    max_attempts: int | None = None,
) -> tuple[Job, bool]:
    """Insert a job unless an active job has the same dedupe key; (job, created)."""
    lane, model = JOB_TYPES[job_type]
    if not isinstance(payload, model):
        payload = model.model_validate(payload.model_dump())
    active_key = _hash_key(dedupe_key or payloads.dedupe_key(job_type, payload))
    if max_attempts is None:
        max_attempts = get_service().get_cached(JobsSettings).max_attempts
    values: dict[str, Any] = {
        "type": job_type,
        "lane": lane,
        "status": status,
        "priority": priority,
        "payload": payload.model_dump(mode="json", by_alias=False),
        "active_key": active_key,
        "video_path": video_path or getattr(payload, "video_path", None),
        "language": language or getattr(payload, "language", None),
        "title": title,
        "requested_by": requested_by,
        "inline": status == JobStatus.RUNNING,  # only run_inline inserts a running job
        "max_attempts": max_attempts,
        "not_before": not_before,
        "started_at": payloads.now() if status == JobStatus.RUNNING else None,
        "warnings": [],
        "updated_at": payloads.now(),  # CLI jobs: the first heartbeat
    }
    while True:  # an active duplicate can appear or finish between the lookup and the insert
        if active_key is not None:
            async with session_scope() as session:
                found = await session.scalar(sa.select(Job).where(Job.active_key == active_key))
            if found is not None:
                return found, False
        job = Job(**values)
        try:
            async with session_scope() as session:
                session.add(job)
        except IntegrityError:
            if active_key is None:
                raise
            continue
        return job, True


async def enqueue(
    job_type: JobType,
    payload: CamelModel,
    *,
    title: str,
    requested_by: RequestedBy,
    priority: int = Priority.NORMAL,
    video_path: str | None = None,
    language: str | None = None,
    dedupe_key: str | None = None,
    not_before: datetime | None = None,
) -> JobRef:
    """Insert a queued job (dedupe on active_key, 01-architecture §4.9), publish job.created,
    wake the lane."""
    job, created = await _insert(
        job_type,
        payload,
        title=title,
        requested_by=requested_by,
        priority=priority,
        video_path=video_path,
        language=language,
        dedupe_key=dedupe_key,
        not_before=not_before,
    )
    if created:
        events.bus.publish(events.EventType.JOB_CREATED, events.JobEvent(job=summary(job)))
        registry.wake(Lane(job.lane))
    return JobRef(id=job.id, created=created, status=JobStatus(job.status))


async def enqueue_generate(
    payload: GeneratePayload,
    *,
    title: str,
    requested_by: RequestedBy,
    priority: int = Priority.NORMAL,
    respect_blocklist: bool = True,
) -> JobRef | None:
    """None when (video_path, language) is blocklisted and respect_blocklist is True."""
    if respect_blocklist and await is_blocklisted(payload.video_path, payload.language):
        return None
    return await enqueue(
        JobType.GENERATE,
        payload,
        title=title,
        requested_by=requested_by,
        priority=priority,
        video_path=payload.video_path,
        language=payload.language,
    )


async def is_blocklisted(video_path: str, language: str | None) -> bool:
    """A row for this language, or an "all languages" row (``language`` NULL), blocks it."""
    languages: sa.ColumnElement[bool] = BlocklistEntry.language.is_(None)
    if language is not None:
        languages = sa.or_(languages, BlocklistEntry.language == language)
    async with session_scope() as session:
        found = await session.scalar(
            sa.select(BlocklistEntry.id).where(BlocklistEntry.video_path == video_path, languages)
        )
    return found is not None


async def cancel(job_id: int) -> events.JobSummary:
    """Queued and paused jobs are cancelled at once; a running job stops at its next checkpoint
    or, after ``jobs.cancel_grace_s``, is cancelled forcibly (section 4.7)."""
    job = await transition(
        job_id, (JobStatus.QUEUED, JobStatus.PAUSED), **terminal_values(JobStatus.CANCELLED)
    )
    if job is None:
        job = await update_job(job_id, (JobStatus.RUNNING,), cancel_requested=True)
        if job is None:
            raise await _conflict(job_id, "cancel")
        ctx = context.RUNNING.get(job_id)
        if ctx is not None:
            ctx.request_cancel(get_service().get_cached(JobsSettings).cancel_grace_s)
    return summary(job)


async def pause(job_id: int) -> events.JobSummary:
    """Queued jobs pause at once; a running job pauses at its next checkpoint."""
    job = await transition(
        job_id, (JobStatus.QUEUED,), status=JobStatus.PAUSED, pause_reason=PauseReason.USER
    )
    if job is None:
        job = await update_job(job_id, (JobStatus.RUNNING,), pause_requested=True)
        if job is None:
            async with session_scope() as session:
                job = await get_job(session, job_id)
            if job.status != JobStatus.PAUSED:
                raise await _conflict(job_id, "pause")
        elif (ctx := context.RUNNING.get(job_id)) is not None:
            ctx.pause_requested = True
    return summary(job)


async def refresh_translation(_session: AsyncSession, job: Job) -> None:
    """``then`` hook of a requeue after a ``model_unavailable`` pause: the snapshot takes the live
    ``translation`` section (models, provider connection, price table), because the user was
    asked to choose another model; the stored batch plan stays (01-architecture.md section
    4.6)."""
    if job.snapshot is not None:
        live = get_service().get_cached(TranslationSettings)
        job.snapshot = {**job.snapshot, "translation": secrets.strip_secrets(live)}


async def resume(job_id: int, *, override_budget: bool = False) -> events.JobSummary:
    """Paused → queued. ``override_budget`` lifts the per-job cap and the unknown-price pause
    for this job (``budget_override``); a pause request not yet acknowledged is withdrawn. A job
    paused because its model is no longer offered takes the live translation settings."""
    extra: dict[str, Any] = {"budget_override": True} if override_budget else {}
    async with session_scope() as session:
        reason = await session.scalar(sa.select(Job.pause_reason).where(Job.id == job_id))
    job = await transition(
        job_id,
        (JobStatus.PAUSED,),
        refresh_translation if reason == PauseReason.MODEL_UNAVAILABLE else None,
        status=JobStatus.QUEUED,
        pause_reason=None,
        pause_requested=False,
        not_before=None,
        **extra,
    )
    if job is None:
        job = await update_job(job_id, (JobStatus.RUNNING,), pause_requested=False, **extra)
        if job is None:
            raise await _conflict(job_id, "resume")
        ctx = context.RUNNING.get(job_id)
        if ctx is not None:
            ctx.pause_requested = False
    return summary(job)


async def retry(job_id: int, *, from_scratch: bool = False) -> events.JobSummary:
    """Failed or cancelled → queued with ``attempt = 0``. The job resumes from its completed
    stages and batches; ``from_scratch`` first deletes the work dir, the stage and batch rows and
    the snapshot (section 4.6)."""
    async with session_scope() as session:
        job = await get_job(session, job_id)
        key = payloads.dedupe_key(
            JobType(job.type), JOB_TYPES[JobType(job.type)][1].model_validate(job.payload)
        )

    async def wipe(session: AsyncSession, job: Job) -> None:
        for table in (JobStage, JobBatch):
            await session.execute(sa.delete(table).where(table.job_id == job.id))
        await asyncio.to_thread(shutil.rmtree, context.work_dir_of(job.id), ignore_errors=True)

    values: dict[str, Any] = {
        "status": JobStatus.QUEUED,
        "active_key": _hash_key(key),
        "attempt": 0,
        "not_before": None,
        "error_code": None,
        "error_message": None,
        "result": None,
        "started_at": None,
        "finished_at": None,
        "pause_reason": None,
        "budget_override": False,  # an override covers one run; a retry asks again
    }
    if from_scratch:
        values |= {"snapshot": None, "current_stage": None, "progress": 0.0, "warnings": []}
    try:
        updated = await transition(
            job_id,
            (JobStatus.FAILED, JobStatus.CANCELLED),
            wipe if from_scratch else None,
            **values,
        )
    except IntegrityError:
        raise Conflict(
            f"cannot retry job {job_id}: an active job for the same item exists"
        ) from None
    if updated is None:
        raise await _conflict(job_id, "retry")
    return summary(updated)


async def set_priority(job_id: int, priority: int) -> events.JobSummary:
    job = await transition(job_id, ACTIVE, priority=priority)
    if job is None:
        raise await _conflict(job_id, "change the priority of")
    return summary(job)


async def remove(job_id: int) -> None:
    """Delete a terminal job (its stage and batch rows cascade; ledger and blocklist rows keep
    their data with ``job_id`` NULL) and its work dir."""
    async with session_scope() as session:
        deleted = await session.scalar(
            sa.delete(Job).where(Job.id == job_id, Job.status.in_(TERMINAL)).returning(Job.id)
        )
    if deleted is None:
        raise await _conflict(job_id, "remove")
    await asyncio.to_thread(shutil.rmtree, context.work_dir_of(job_id), ignore_errors=True)


async def reset_running_units(session: AsyncSession, job_ids: Collection[int]) -> None:
    """Running stages and batches of these jobs back to ``pending`` (their run has ended)."""
    for table in (JobStage, JobBatch):
        await session.execute(
            sa.update(table)
            .where(table.job_id.in_(list(job_ids)), table.status == payloads.StageStatus.RUNNING)
            .values(status=payloads.StageStatus.PENDING)
        )


async def reset_units_of(session: AsyncSession, job: Job) -> None:
    """``then`` hook of a transition that ends a run without completing the job."""
    await reset_running_units(session, [job.id])


def _inline_is_stale() -> sa.ColumnElement[bool]:
    """An inline run whose CLI process stopped refreshing ``updated_at`` (``workers.HEARTBEAT_S``).
    Ownership follows the run (``Job.inline``), not ``requested_by``: a retried or resumed CLI job
    is claimed and run by a server worker, which has no heartbeat."""
    cutoff = payloads.now() - timedelta(seconds=INLINE_STALE_S)
    return sa.and_(Job.inline, Job.updated_at < cutoff)


async def fail_stale_inline() -> int:
    """Fail running inline jobs whose CLI process is gone (no heartbeat for ``INLINE_STALE_S``).
    They are never requeued: the CLI owns its run, and a server worker would duplicate the work."""
    async with session_scope() as session:
        ids = list(
            await session.scalars(
                sa.select(Job.id).where(Job.status == JobStatus.RUNNING, _inline_is_stale())
            )
        )
    failed = 0
    for job_id in ids:
        job = await transition(
            job_id,
            (JobStatus.RUNNING,),
            reset_units_of,
            **terminal_values(JobStatus.FAILED),
            error_code="cli_interrupted",
            error_message="The command-line run that owned this job stopped.",
        )
        failed += job is not None
    return failed


async def recover() -> int:
    """Start-up crash recovery (section 4.6): jobs left ``running`` go back to ``queued`` with
    attempt and priority unchanged, and their running stages and batches to ``pending``. A job
    whose cancel or pause request was never acknowledged is cancelled or paused instead. Inline
    runs are left to their CLI process while its heartbeat is fresh and failed once it is stale.
    Returns the number of jobs requeued."""
    await fail_stale_inline()
    async with session_scope() as session:
        jobs = list(
            await session.scalars(
                sa.select(Job).where(Job.status == JobStatus.RUNNING, sa.not_(Job.inline))
            )
        )
        await reset_running_units(session, [job.id for job in jobs])
    requeued = 0
    for job in jobs:
        if job.cancel_requested:
            values = terminal_values(JobStatus.CANCELLED)
        elif job.pause_requested:
            values = {
                "status": JobStatus.PAUSED,
                "pause_reason": PauseReason.USER,
                "pause_requested": False,
            }
        else:
            values = {"status": JobStatus.QUEUED, "eta_s": None}
            requeued += 1
        await transition(job.id, (JobStatus.RUNNING,), **values)
    return requeued


async def claim(lane: Lane, types: Collection[JobType]) -> Job | None:
    """Claim the next due job of ``lane`` (``ORDER BY priority DESC, id ASC``) with an atomic
    queued → running update (section 2.3)."""
    while types:
        async with session_scope() as session:
            candidates = list(
                await session.scalars(
                    sa.select(Job.id)
                    .where(
                        Job.lane == lane,
                        Job.status == JobStatus.QUEUED,
                        Job.type.in_(list(types)),
                        sa.or_(Job.not_before.is_(None), Job.not_before <= payloads.now()),
                    )
                    .order_by(Job.priority.desc(), Job.id.asc())
                    .limit(CLAIM_CANDIDATES)
                )
            )
        if not candidates:
            return None
        for job_id in candidates:
            job = await transition(
                job_id,
                (JobStatus.QUEUED,),
                status=JobStatus.RUNNING,
                inline=False,  # a server worker runs it now, whoever requested it
                started_at=sa.func.coalesce(
                    Job.started_at, sa.literal(payloads.now(), UtcDateTime)
                ),
            )
            if job is not None:
                return job
    return None


async def run_inline(
    job_type: JobType,
    payload: CamelModel,
    *,
    title: str,
    on_progress: Callable[[events.JobProgress], None],
) -> events.JobSummary:
    """CLI: create the job already claimed by this process and run its handler in the foreground.

    Inline jobs get one attempt (no queued retry that only a server would pick up) and are
    cancelled when the CLI task is cancelled (Ctrl+C).
    """
    from parlarr.jobs import workers  # workers imports this module

    if not registry.has_handler(job_type):
        raise ParlarrError(f"no handler is registered for {job_type} jobs", code="no_handler")
    job, created = await _insert(
        job_type,
        payload,
        title=title,
        requested_by=RequestedBy.CLI,
        priority=Priority.HIGH,
        video_path=None,
        language=None,
        dedupe_key=None,
        not_before=None,
        status=JobStatus.RUNNING,
        max_attempts=1,
    )
    if not created:
        raise Conflict(f"job {job.id} for the same item is already {job.status}")
    events.bus.publish(events.EventType.JOB_CREATED, events.JobEvent(job=summary(job)))
    resources.configure(get_service().get_cached(JobsSettings))
    return summary(await workers.execute(job, on_progress=on_progress, inline=True))

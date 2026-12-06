"""Activity: queue, history, job detail and actions, bulk actions and the blocklist
(02-contracts.md section 13, owner PR-09)."""

import contextlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import IntegrityError

from parlarr.api.models import ERROR_RESPONSES, Page
from parlarr.core.errors import BadRequest, Conflict, NotFound, ParlarrError
from parlarr.core.events import JobSummary
from parlarr.core.models import CamelModel
from parlarr.core.paths import resolve_within
from parlarr.db.models.jobs import BlocklistEntry, Job, JobBatch, JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import ACTIVE, JOB_TYPES, TERMINAL, JobStatus, JobType, Lane
from parlarr.settings.service import get_service

router = APIRouter(tags=["activity"], responses=ERROR_RESPONSES)


class StageResource(CamelModel):
    stage: str
    position: int
    status: str
    progress: float
    message: str | None
    attempt: int
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    data: dict[str, Any] | None


class BatchSummary(CamelModel):
    total: int
    completed: int
    failed: int


class JobDetail(JobSummary):
    payload: dict[str, Any]
    stages: list[StageResource]
    batches: dict[str, BatchSummary]
    warnings: list[dict[str, Any]]
    result: dict[str, Any] | None


class ResumeRequest(CamelModel):
    override_budget: bool = False


class RetryRequest(CamelModel):
    from_scratch: bool = False


class PriorityUpdate(CamelModel):
    priority: int = Field(ge=-100, le=100)


class JobBulkRequest(CamelModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    action: Literal["cancel", "retry", "remove", "blocklist"]


class JobBulkResult(CamelModel):
    succeeded: list[int]
    failed: list[dict[str, Any]]  # [{"id", "code", "message"}]


class BlocklistResource(CamelModel):
    id: int
    video_path: str
    language: str | None
    job_id: int | None
    reason: str
    created_at: datetime


class BlocklistCreate(CamelModel):
    video_path: str | None = Field(None, min_length=1, max_length=4096)
    job_id: int | None = None
    language: str | None = Field(None, min_length=2, max_length=8)
    reason: str = Field("Added manually", min_length=1, max_length=1000)


# --- paging (01-architecture.md section 10) ---


class Paging(CamelModel):
    page: int
    page_size: int
    sort_key: str | None
    sort_direction: Literal["asc", "desc"] | None


def paging(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=500)] = 50,
    sort_key: Annotated[str | None, Query(alias="sortKey", max_length=64)] = None,
    sort_direction: Annotated[Literal["asc", "desc"] | None, Query(alias="sortDirection")] = None,
) -> Paging:
    return Paging(page=page, page_size=page_size, sort_key=sort_key, sort_direction=sort_direction)


PagingDep = Annotated[Paging, Depends(paging)]


async def paged[T](
    query: sa.Select[T],
    paging: Paging,
    sort_keys: Mapping[str, Any],  # sortKey -> mapped column
    default_order: Sequence[Any],
    tiebreak: Any,
) -> tuple[int, list[T]]:
    """Total count and one page of rows. ``sortKey`` must be one of ``sort_keys``."""
    order = list(default_order)
    if paging.sort_key is not None:
        column = sort_keys.get(paging.sort_key)
        if column is None:
            raise BadRequest(
                f"sortKey must be one of {', '.join(sorted(sort_keys))}",
                details={"sortKey": paging.sort_key},
            )
        descending = paging.sort_direction == "desc"
        # NULLs last in both directions, the same on SQLite and PostgreSQL.
        order = [(column.desc() if descending else column.asc()).nulls_last(), tiebreak]
    async with session_scope() as session:
        total = await session.scalar(sa.select(sa.func.count()).select_from(query.subquery()))
        rows = await session.scalars(
            query.order_by(*order)
            .offset((paging.page - 1) * paging.page_size)
            .limit(paging.page_size)
        )
        return int(total or 0), list(rows)


JOB_SORT_KEYS: dict[str, Any] = {
    "id": Job.id,
    "priority": Job.priority,
    "title": Job.title,
    "status": Job.status,
    "type": Job.type,
    "language": Job.language,
    "progress": Job.progress,
    "costUsd": Job.cost_microusd,
    "createdAt": Job.created_at,
    "startedAt": Job.started_at,
    "finishedAt": Job.finished_at,
}


def _job_page(paging: Paging, total: int, jobs: list[Job]) -> Page[JobSummary]:
    return Page[JobSummary](
        page=paging.page,
        page_size=paging.page_size,
        total_records=total,
        records=[queue.summary(job) for job in jobs],
    )


@router.get("/queue", response_model=Page[JobSummary])
async def get_queue(
    paging: PagingDep,
    lane: Lane = Lane.MEDIA,
    status: Annotated[list[JobStatus] | None, Query()] = None,
) -> Page[JobSummary]:
    """Active jobs of one lane (default: queued, running and paused), in claim order."""
    query = sa.select(Job).where(Job.lane == lane, Job.status.in_(status or list(ACTIVE)))
    total, jobs = await paged(
        query, paging, JOB_SORT_KEYS, [Job.priority.desc(), Job.id.asc()], Job.id.asc()
    )
    return _job_page(paging, total, jobs)


@router.get("/history", response_model=Page[JobSummary])
async def get_history(
    paging: PagingDep,
    status: Annotated[list[JobStatus] | None, Query()] = None,
    type: JobType | None = None,
    video_path: Annotated[list[str] | None, Query(alias="videoPath", max_length=500)] = None,
    since: datetime | None = None,
) -> Page[JobSummary]:
    """Jobs by status (default: completed, failed and cancelled), newest first."""
    query = sa.select(Job).where(Job.status.in_(status or list(TERMINAL)))
    if type is not None:
        query = query.where(Job.type == type)
    if video_path:
        query = query.where(Job.video_path.in_(video_path))
    if since is not None:
        query = query.where(Job.finished_at >= since)
    total, jobs = await paged(
        query, paging, JOB_SORT_KEYS, [Job.finished_at.desc(), Job.id.desc()], Job.id.desc()
    )
    return _job_page(paging, total, jobs)


def _camel_keys(value: Any) -> Any:
    """camelCase the identifier keys of a stored snake_case JSON value (paths, codes and other
    data keys are left as they are)."""
    if isinstance(value, dict):
        return {to_camel(k) if k.isidentifier() else k: _camel_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_camel_keys(v) for v in value]
    return value


@router.get("/jobs/{id:int}", response_model=JobDetail)
async def get_job(id: int) -> JobDetail:
    async with session_scope() as session:
        job = await queue.get_job(session, id)
        stages = await session.scalars(
            sa.select(JobStage).where(JobStage.job_id == id).order_by(JobStage.position)
        )
        batch_rows = await session.execute(
            sa.select(JobBatch.stage, JobBatch.status, sa.func.count())
            .where(JobBatch.job_id == id)
            .group_by(JobBatch.stage, JobBatch.status)
        )
        batches: dict[str, BatchSummary] = {}
        for stage, status, count in batch_rows:
            entry = batches.setdefault(stage, BatchSummary(total=0, completed=0, failed=0))
            entry.total += count
            entry.completed += count if status == "completed" else 0
            entry.failed += count if status == "failed" else 0
        stage_list = [
            StageResource(
                stage=s.stage,
                position=s.position,
                status=s.status,
                progress=s.progress,
                message=s.message,
                attempt=s.attempt,
                error=s.error,
                started_at=s.started_at,
                finished_at=s.finished_at,
                data=_camel_keys(s.data),
            )
            for s in stages
        ]
    payload_model = JOB_TYPES[JobType(job.type)][1]
    return JobDetail(
        **queue.summary(job).model_dump(),
        payload=payload_model.model_validate(job.payload).model_dump(mode="json"),
        stages=stage_list,
        batches=batches,
        warnings=job.warnings,
        result=_camel_keys(job.result),
    )


@router.post("/jobs/{id:int}/cancel", response_model=JobSummary)
async def cancel_job(id: int) -> JobSummary:
    return await queue.cancel(id)


@router.post("/jobs/{id:int}/pause", response_model=JobSummary)
async def pause_job(id: int) -> JobSummary:
    return await queue.pause(id)


@router.post("/jobs/{id:int}/resume", response_model=JobSummary)
async def resume_job(id: int, body: ResumeRequest | None = None) -> JobSummary:
    """``overrideBudget`` lets a job paused by the per-job cap or an unknown price continue."""
    return await queue.resume(id, override_budget=bool(body and body.override_budget))


@router.post("/jobs/{id:int}/retry", response_model=JobSummary)
async def retry_job(id: int, body: RetryRequest | None = None) -> JobSummary:
    """Resume a failed or cancelled job; ``fromScratch`` discards its progress first."""
    return await queue.retry(id, from_scratch=bool(body and body.from_scratch))


@router.put("/jobs/{id:int}/priority", response_model=JobSummary)
async def set_job_priority(id: int, body: PriorityUpdate) -> JobSummary:
    return await queue.set_priority(id, body.priority)


@router.delete("/jobs/{id:int}", status_code=204, response_class=Response)
async def remove_job(id: int) -> Response:
    """Delete a finished job from the history, with its work folder."""
    await queue.remove(id)
    return Response(status_code=204)


async def _blocklist_job(job_id: int, reason: str) -> BlocklistEntry:
    async with session_scope() as session:
        job = await queue.get_job(session, job_id)
    if job.video_path is None:
        raise BadRequest(f"job {job_id} has no video file to blocklist")
    return await _add_blocklist(job.video_path, job.language, job.id, reason)


async def _add_blocklist(
    video_path: str, language: str | None, job_id: int | None, reason: str
) -> BlocklistEntry:
    entry = BlocklistEntry(video_path=video_path, language=language, job_id=job_id, reason=reason)
    try:
        async with session_scope() as session:
            session.add(entry)
    except IntegrityError:
        raise Conflict("this file and language are already on the blocklist") from None
    return entry


@router.post("/jobs/bulk", response_model=JobBulkResult)
async def bulk_jobs(body: JobBulkRequest) -> JobBulkResult:
    """Apply one action to many jobs; each id's outcome is reported separately."""
    result = JobBulkResult(succeeded=[], failed=[])
    for job_id in dict.fromkeys(body.ids):
        try:
            match body.action:
                case "cancel":
                    await queue.cancel(job_id)
                case "retry":
                    await queue.retry(job_id)
                case "remove":
                    await queue.remove(job_id)
                case "blocklist":
                    # Already blocklisted is the outcome the user asked for.
                    with contextlib.suppress(Conflict):
                        await _blocklist_job(job_id, "Added from Activity")
        except ParlarrError as exc:
            result.failed.append({"id": job_id, "code": exc.code, "message": exc.message})
        else:
            result.succeeded.append(job_id)
    return result


def _blocklist_resource(entry: BlocklistEntry) -> BlocklistResource:
    return BlocklistResource(
        id=entry.id,
        video_path=entry.video_path,
        language=entry.language,
        job_id=entry.job_id,
        reason=entry.reason,
        created_at=entry.created_at,
    )


@router.get("/blocklist", response_model=Page[BlocklistResource])
async def get_blocklist(paging: PagingDep) -> Page[BlocklistResource]:
    sort_keys: dict[str, Any] = {
        "id": BlocklistEntry.id,
        "videoPath": BlocklistEntry.video_path,
        "language": BlocklistEntry.language,
        "createdAt": BlocklistEntry.created_at,
    }
    total, entries = await paged(
        sa.select(BlocklistEntry),
        paging,
        sort_keys,
        [BlocklistEntry.id.desc()],
        BlocklistEntry.id.desc(),
    )
    return Page[BlocklistResource](
        page=paging.page,
        page_size=paging.page_size,
        total_records=total,
        records=[_blocklist_resource(e) for e in entries],
    )


async def library_roots() -> list[str]:
    """``media_management.library_roots`` (PR-10); empty while that section does not exist,
    which rejects every path (01-architecture.md section 6.2)."""
    try:
        section = await get_service().get_by_name("media_management")
    except NotFound:
        return []
    return list(getattr(section, "library_roots", []))


@router.post("/blocklist", response_model=BlocklistResource, status_code=201)
async def add_blocklist(body: BlocklistCreate) -> BlocklistResource:
    """Block a file (one language, or all with ``language`` null) from automatic generation:
    by ``jobId`` (the job's file and language) or by ``videoPath`` inside a library root."""
    if body.job_id is not None:
        async with session_scope() as session:
            job = await queue.get_job(session, body.job_id)
        if job.video_path is None:
            raise BadRequest(f"job {body.job_id} has no video file to blocklist")
        path, language = job.video_path, body.language or job.language
    elif body.video_path is not None:
        path, language = str(resolve_within(body.video_path, await library_roots())), body.language
    else:
        raise BadRequest("give a videoPath or a jobId")
    return _blocklist_resource(await _add_blocklist(path, language, body.job_id, body.reason))


@router.delete("/blocklist/{id:int}", status_code=204, response_class=Response)
async def remove_blocklist(id: int) -> Response:
    async with session_scope() as session:
        deleted = await session.scalar(
            sa.delete(BlocklistEntry).where(BlocklistEntry.id == id).returning(BlocklistEntry.id)
        )
    if deleted is None:
        raise NotFound(f"blocklist entry {id} does not exist")
    return Response(status_code=204)

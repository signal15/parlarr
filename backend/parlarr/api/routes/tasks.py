"""System → Tasks: scheduled tasks, their schedule and "run now" (02-contracts.md section 13,
owner PR-09)."""

from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import Field

from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import Job, ScheduledTask
from parlarr.db.session import session_scope
from parlarr.jobs import scheduler
from parlarr.jobs.payloads import JobStatus
from parlarr.jobs.queue import JobRef

router = APIRouter(prefix="/system/tasks", tags=["system"], responses=ERROR_RESPONSES)


class TaskResource(CamelModel):
    name: str
    title: str
    job_type: str
    interval_minutes: int
    enabled: bool
    last_started_at: datetime | None
    last_finished_at: datetime | None
    last_duration_ms: int | None
    last_status: str | None
    next_run_at: datetime | None
    running: bool


class TaskUpdate(CamelModel):
    interval_minutes: int = Field(ge=5, le=43200)
    enabled: bool


def _resource(
    info: scheduler.TaskInfo, row: ScheduledTask, last_job_status: str | None
) -> TaskResource:
    started, finished = row.last_started_at, row.last_finished_at
    duration = None
    if started is not None and finished is not None:
        duration = int((finished - started).total_seconds() * 1000)
    return TaskResource(
        name=info.name,
        title=info.title,
        job_type=info.job_type,
        interval_minutes=row.interval_minutes,
        enabled=row.enabled,
        last_started_at=started,
        last_finished_at=finished,
        last_duration_ms=duration,
        last_status=row.last_status,
        next_run_at=row.next_run_at,
        running=last_job_status == JobStatus.RUNNING,
    )


async def _resources(names: list[str]) -> list[TaskResource]:
    await scheduler.ensure_rows()
    registered = scheduler.tasks()
    async with session_scope() as session:
        rows = await session.execute(
            sa.select(ScheduledTask, Job.status)
            .outerjoin(Job, Job.id == ScheduledTask.last_job_id)
            .where(ScheduledTask.name.in_(names))
            .order_by(ScheduledTask.name)
        )
        return [_resource(registered[row.name], row, status) for row, status in rows]


@router.get("", response_model=list[TaskResource])
async def get_tasks() -> list[TaskResource]:
    return await _resources(list(scheduler.tasks()))


@router.put("/{name}", response_model=TaskResource)
async def update_task(name: str, body: TaskUpdate) -> TaskResource:
    await scheduler.update_task(name, interval_minutes=body.interval_minutes, enabled=body.enabled)
    return (await _resources([name]))[0]


@router.post("/{name}/run", response_model=JobRef)
async def run_task(name: str) -> JobRef:
    """Enqueue the task now; a run already in progress is returned with ``created=false``."""
    return await scheduler.run_task_now(name)

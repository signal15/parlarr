"""Job handler registry and lane wake-ups (02-contracts.md section 8.3).

Handlers are registered at start-up from ``api/lifespan.py`` (01-architecture.md section 2.1
step 9). Dispatchers claim only job types that have a handler; other jobs wait in the queue.
"""

import asyncio
from typing import TYPE_CHECKING, Protocol

from parlarr.core.models import CamelModel
from parlarr.jobs.payloads import JOB_TYPES, JobType, Lane

if TYPE_CHECKING:
    from parlarr.jobs.context import JobContext


class JobHandler(Protocol):
    async def __call__(self, ctx: JobContext) -> CamelModel | None: ...  # return -> jobs.result


_handlers: dict[JobType, JobHandler] = {}
# One event per lane, created by workers.start(); set by enqueue, resume, retry and job exits.
_wake: dict[Lane, asyncio.Event] = {}


def register(job_type: JobType, handler: JobHandler) -> None:
    _handlers[job_type] = handler
    wake(JOB_TYPES[job_type][0])


def has_handler(job_type: JobType) -> bool:
    return job_type in _handlers


def get_handler(job_type: JobType) -> JobHandler | None:
    return _handlers.get(job_type)


def types_for(lane: Lane) -> list[JobType]:
    """Registered job types that run on ``lane``."""
    return [t for t in _handlers if JOB_TYPES[t][0] is lane]


def wake(lane: Lane) -> None:
    event = _wake.get(lane)
    if event is not None:
        event.set()

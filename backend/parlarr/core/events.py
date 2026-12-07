"""In-process publish/subscribe event bus (brief D7, 01-architecture.md section 2.4).

``publish`` never blocks and never raises. Each subscription has a bounded queue; on overflow
the oldest events are dropped and the subscriber receives one ``Resync``. Events are
notifications only: the database is the source of truth. Payload models are those of
02-contracts.md section 9.
"""

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel

from parlarr.core.models import CamelModel

log = logging.getLogger(__name__)


class EventType(StrEnum):
    JOB_CREATED = "job.created"
    JOB_UPDATED = "job.updated"
    JOB_PROGRESS = "job.progress"
    JOB_COMPLETED = "job.completed"
    JOB_FAILED = "job.failed"
    JOB_CANCELLED = "job.cancelled"
    COST_UPDATED = "cost.updated"
    BUDGET_CAP_REACHED = "budget.cap_reached"
    TASK_STARTED = "task.started"
    TASK_FINISHED = "task.finished"
    OUTPUT_WRITTEN = "output.written"
    OUTPUT_DELETED = "output.deleted"
    CUESET_UPDATED = "cueset.updated"
    LIBRARY_SYNC_STARTED = "library.sync_started"
    LIBRARY_SYNC_FINISHED = "library.sync_finished"
    LIBRARY_ITEM_CHANGED = "library.item_changed"
    MEDIA_IMPORTED = "media.imported"
    RECOMMENDATIONS_NEW = "recommendations.new"
    SETTINGS_UPDATED = "settings.updated"
    CONNECTIONS_CHANGED = "connections.changed"
    SYSTEM_SHUTDOWN = "system.shutdown"


# --- payload models (02-contracts.md section 9) ---


class JobSummary(CamelModel):  # also the REST JobResource
    id: int
    type: str
    lane: str
    status: str
    priority: int
    title: str
    video_path: str | None
    language: str | None
    requested_by: str
    attempt: int
    max_attempts: int
    current_stage: str | None
    progress: float
    progress_message: str | None
    eta_seconds: int | None
    pause_reason: str | None
    error_code: str | None
    error_message: str | None
    cost_usd: float
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    not_before: datetime | None


class JobEvent(CamelModel):
    job: JobSummary


class JobProgress(CamelModel):
    job_id: int
    status: str
    stage: str | None
    stage_index: int | None
    stage_count: int | None
    stage_progress: float
    overall: float
    message: str
    done: int | None
    total: int | None
    eta_seconds: int | None
    cost_usd: float


class CostUpdated(CamelModel):
    job_id: int | None
    job_cost_usd: float | None
    today_usd: float
    month_usd: float


class BudgetCapReached(CamelModel):
    scope: Literal["job", "daily", "monthly", "price_unknown"]
    limit_usd: float | None
    spent_usd: float
    estimate_usd: float | None
    job_id: int | None
    job_title: str | None
    model: str | None = None  # price_unknown: the model without a price


class TaskEvent(CamelModel):
    name: str
    job_id: int
    status: str


class GeneratedFileInfo(CamelModel):
    id: int
    path: str
    kind: Literal["ass", "srt"]
    layout: Literal["inline", "column"] | None
    language: str


class OutputWritten(CamelModel):
    job_id: int | None
    video_path: str
    language: str
    files: list[GeneratedFileInfo]
    title_kind: str | None
    title_id: int | None


class OutputDeleted(CamelModel):
    video_path: str
    paths: list[str]


class CueSetUpdated(CamelModel):
    cue_set_id: int
    video_path: str
    language: str
    edited_indexes: list[int]


class SyncStarted(CamelModel):
    connection_id: int | None
    full: bool


class SyncFinished(CamelModel):
    connection_id: int | None
    added: int
    updated: int
    removed: int
    errors: list[str]


class ItemChanged(CamelModel):
    kind: Literal["movie", "series", "episode", "media_file"]
    id: int
    change: Literal["added", "updated", "deleted", "renamed"]
    video_path: str | None
    previous_path: str | None


class MediaImported(CamelModel):
    connection_id: int
    media_file_id: int
    video_path: str
    title_kind: Literal["movie", "episode"]
    title_id: int
    is_upgrade: bool


class RecommendationItem(CamelModel):
    title_kind: Literal["movie", "series"]
    title_id: int
    title: str
    language: str
    score: float


class RecommendationsNew(CamelModel):
    count: int
    items: list[RecommendationItem]


class SettingsUpdated(CamelModel):
    section: str


class ConnectionsChanged(CamelModel):
    id: int
    kind: str
    change: Literal["created", "updated", "deleted"]


class SystemShutdown(CamelModel):
    restart: bool


PAYLOADS: dict[EventType, type[CamelModel]] = {
    EventType.JOB_CREATED: JobEvent,
    EventType.JOB_UPDATED: JobEvent,
    EventType.JOB_PROGRESS: JobProgress,
    EventType.JOB_COMPLETED: JobEvent,
    EventType.JOB_FAILED: JobEvent,
    EventType.JOB_CANCELLED: JobEvent,
    EventType.COST_UPDATED: CostUpdated,
    EventType.BUDGET_CAP_REACHED: BudgetCapReached,
    EventType.TASK_STARTED: TaskEvent,
    EventType.TASK_FINISHED: TaskEvent,
    EventType.OUTPUT_WRITTEN: OutputWritten,
    EventType.OUTPUT_DELETED: OutputDeleted,
    EventType.CUESET_UPDATED: CueSetUpdated,
    EventType.LIBRARY_SYNC_STARTED: SyncStarted,
    EventType.LIBRARY_SYNC_FINISHED: SyncFinished,
    EventType.LIBRARY_ITEM_CHANGED: ItemChanged,
    EventType.MEDIA_IMPORTED: MediaImported,
    EventType.RECOMMENDATIONS_NEW: RecommendationsNew,
    EventType.SETTINGS_UPDATED: SettingsUpdated,
    EventType.CONNECTIONS_CHANGED: ConnectionsChanged,
    EventType.SYSTEM_SHUTDOWN: SystemShutdown,
}


# --- bus ---


class Event(CamelModel):
    type: EventType
    data: dict[str, Any]  # payload model dumped by alias


@dataclass(frozen=True)
class Resync:
    """Yielded once when the subscriber's queue overflowed and events were dropped."""

    dropped: int


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


class Subscription:
    def __init__(self, bus: EventBus, types: Collection[EventType] | None, maxsize: int) -> None:
        self._bus = bus
        self._types = frozenset(types) if types is not None else None
        self._items: deque[Event] = deque()
        self._maxsize = maxsize
        self._dropped = 0
        self._closed = False
        self._wake = asyncio.Event()
        self._loop = asyncio.get_running_loop()

    def _push(self, event: Event) -> None:
        if self._types is not None and event.type not in self._types:
            return
        if _running_loop() is self._loop:
            self._put(event)
        else:  # published from a worker thread or another loop
            self._loop.call_soon_threadsafe(self._put, event)

    def _put(self, event: Event) -> None:
        if len(self._items) >= self._maxsize:
            self._items.popleft()
            self._dropped += 1
        self._items.append(event)
        self._wake.set()

    def __aiter__(self) -> AsyncIterator[Event | Resync]:
        return self

    async def __anext__(self) -> Event | Resync:
        while not self._closed:
            if self._dropped:
                dropped, self._dropped = self._dropped, 0
                return Resync(dropped)
            if self._items:
                return self._items.popleft()
            self._wake.clear()
            await self._wake.wait()
        raise StopAsyncIteration

    def close(self) -> None:
        self._closed = True
        self._bus._subscriptions.discard(self)
        self._wake.set()


Handler = Callable[[Event], Awaitable[None]]
DRAIN_GRACE_S = 1.0  # shutdown: running handlers get this long before they are cancelled


class EventBus:
    def __init__(self) -> None:
        self._subscriptions: set[Subscription] = set()
        self._handlers: dict[EventType, list[tuple[Handler, asyncio.AbstractEventLoop]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def publish(self, type_: EventType, data: BaseModel) -> None:
        """Fan out without blocking; never raises."""
        try:
            event = Event(type=type_, data=data.model_dump(mode="json", by_alias=True))
            for subscription in list(self._subscriptions):
                subscription._push(event)
            for handler, loop in list(self._handlers.get(type_, ())):
                if _running_loop() is loop:
                    self._start(handler, event)
                else:
                    loop.call_soon_threadsafe(self._start, handler, event)
        except Exception:
            log.exception("publishing %s failed", type_)

    def subscribe(
        self, types: Collection[EventType] | None = None, *, maxsize: int = 1000
    ) -> Subscription:
        """Queue-backed subscription; None = all types. Call from the event loop."""
        subscription = Subscription(self, types, maxsize)
        self._subscriptions.add(subscription)
        return subscription

    def on(self, type_: EventType, handler: Handler) -> Callable[[], None]:
        """Run handler as a task for each event of type_; returns an unsubscribe function.

        Call from the event loop the handler should run on.
        """
        entry = (handler, asyncio.get_running_loop())
        self._handlers.setdefault(type_, []).append(entry)

        def unsubscribe() -> None:
            entries = self._handlers.get(type_, [])
            if entry in entries:
                entries.remove(entry)

        return unsubscribe

    async def drain(self, grace: float = DRAIN_GRACE_S) -> None:
        """Wait up to ``grace`` seconds for the handler tasks still running on this loop, then
        cancel the rest and wait until they end.

        Shutdown calls this after unsubscribing and before the database engine goes, so no
        handler outlives the app (issue #82). Handlers get the grace first because one
        cancelled in the middle of a SQLite write can keep the write lock until it is garbage
        collected, which stalls every other writer for the 5 s busy timeout.
        """
        loop = asyncio.get_running_loop()
        tasks = [task for task in self._tasks if task.get_loop() is loop]
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=grace)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def _start(self, handler: Handler, event: Event) -> None:
        task = asyncio.get_running_loop().create_task(self._run(handler, event))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _run(handler: Handler, event: Event) -> None:
        try:
            await handler(event)
        except Exception:
            log.exception("event handler %r failed for %s", handler, event.type)


bus = EventBus()  # process-wide instance; tests may replace it

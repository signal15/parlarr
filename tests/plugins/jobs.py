"""Job system fixtures (docs/design/04-testing.md section 5.2, PR-09): ``job_runner`` (worker
lanes against the test database) and ``clock`` (frozen time for budget windows, the scheduler,
retention and ETA, section 5.4)."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.db import migrate
from parlarr.db.models.jobs import Job
from parlarr.db.session import dispose_engine, init_engine, session_scope
from parlarr.jobs import context, costs, payloads, registry, scheduler, workers
from parlarr.jobs.context import JobCancelled, JobContext
from parlarr.library import recommend
from parlarr.settings import service as settings_service
from parlarr.settings.registry import load_sections

TEST_TZ = "Europe/Paris"


@pytest.fixture(autouse=True)
def _isolated_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Handlers, scheduled tasks and running contexts are process-wide: one set per test."""
    monkeypatch.setattr(registry, "_handlers", {})
    monkeypatch.setattr(registry, "_wake", {})
    monkeypatch.setattr(scheduler, "_tasks", {})
    monkeypatch.setattr(context, "RUNNING", {})
    monkeypatch.setattr(costs, "service", costs.CostService())  # lock and reservations
    # The refresh triggers' counters (issue #159): a refresh an earlier test requested but never
    # ran left _requested above _covered, so the next completed refresh enqueued another one.
    monkeypatch.setattr(recommend, "_requested", 0)
    monkeypatch.setattr(recommend, "_covered", 0)
    monkeypatch.setattr(recommend, "_after_sync", False)


@dataclass
class Clock:
    """Frozen ``payloads.now()`` and ``payloads.monotonic()``; ``advance`` moves both."""

    now: datetime
    mono: float = 1000.0

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.mono += seconds

    def set_local(self, *args: int) -> None:
        """Set the time from local wall-clock fields in the test time zone (``TEST_TZ``)."""
        self.now = datetime(*args).astimezone(UTC)  # year, month, day[, hour, ...]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clock]:
    """Time frozen at 2026-03-10 12:00 UTC, local time zone ``Europe/Paris``."""
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = TEST_TZ
    time.tzset()
    frozen = Clock(datetime(2026, 3, 10, 12, 0, tzinfo=UTC))
    monkeypatch.setattr(payloads, "now", lambda: frozen.now)
    monkeypatch.setattr(payloads, "monotonic", lambda: frozen.mono)
    try:
        yield frozen
    finally:
        if old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old_tz
        time.tzset()


async def job_row(job_id: int) -> Job:
    async with session_scope() as session:
        job = await session.get(Job, job_id)
    assert job is not None
    return job


async def wait_status(job_id: int, *statuses: str, timeout: float = 5) -> Job:
    """Poll the job row until its status is one of ``statuses``."""
    with anyio.fail_after(timeout):
        while (job := await job_row(job_id)).status not in statuses:
            await asyncio.sleep(0.01)
    return job


async def wait_until(predicate: Any, timeout: float = 5) -> None:
    """Poll an async predicate with a deadline."""
    with anyio.fail_after(timeout):
        while not await predicate():
            await asyncio.sleep(0.01)


async def put_settings(section: str, **values: Any) -> None:
    service = settings_service.get_service()
    current = (await service.get_by_name(section)).model_dump(mode="json")
    await service.put(section, current | values)


async def make_job(status: str = "queued", **fields: Any) -> Job:
    """Insert a job row directly (state-machine tests)."""
    values: dict[str, Any] = {
        "type": "cleanup",
        "lane": "system",
        "status": status,
        "payload": {"manual": False},
        "title": "Invented job",
        "requested_by": "api",
        "warnings": [],
    }
    values.update(fields)
    async with session_scope() as session:
        job = Job(**values)
        session.add(job)
    return job


async def job_count() -> int:
    async with session_scope() as session:
        return int(await session.scalar(sa.select(sa.func.count(Job.id))) or 0)


class StubContext:
    """The ``JobContext`` calls a handler makes outside a worker: records progress and raises
    ``JobCancelled`` at checkpoint number ``cancel_at``."""

    def __init__(self, cancel_at: int | None = None) -> None:
        self.cancel_at = cancel_at
        self.checkpoints = 0
        self.stages: list[str | None] = []

    async def checkpoint(self) -> None:
        self.checkpoints += 1
        if self.checkpoints == self.cancel_at:
            raise JobCancelled

    def progress(self, *, stage: str | None, **_: Any) -> None:
        self.stages.append(stage)


@dataclass
class Gate:
    """A handler that records its contexts and waits on ``release`` (optionally calling
    ``checkpoint`` while it waits)."""

    checkpoints: bool = True
    result: Any = None
    started: list[int] = field(default_factory=list)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    contexts: list[JobContext] = field(default_factory=list)

    async def __call__(self, ctx: JobContext) -> Any:
        self.started.append(ctx.job_id)
        self.contexts.append(ctx)
        while not self.release.is_set():
            if self.checkpoints:
                await ctx.checkpoint()
            await asyncio.sleep(0.005)
        return self.result


class EventLog:
    """Every bus event of the given types, in order."""

    def __init__(self, *types: events.EventType) -> None:
        self.subscription = events.bus.subscribe(types or None)
        self.seen: list[events.Event] = []

    def _drain(self) -> None:
        while self.subscription._items:
            self.seen.append(self.subscription._items.popleft())

    def of(self, type_: events.EventType) -> list[dict[str, Any]]:
        self._drain()
        return [e.data for e in self.seen if e.type == type_]

    async def wait(self, type_: events.EventType, count: int = 1, timeout: float = 5) -> None:
        with anyio.fail_after(timeout):
            while len(self.of(type_)) < count:
                await asyncio.sleep(0.01)

    def close(self) -> None:
        self.subscription.close()


@pytest.fixture
async def event_log() -> AsyncIterator[type[EventLog]]:
    logs: list[EventLog] = []

    class Tracked(EventLog):
        def __init__(self, *types: events.EventType) -> None:
            super().__init__(*types)
            logs.append(self)

    yield Tracked
    for log in logs:
        log.close()


@dataclass
class JobRunner:
    """Worker lanes running against the test database."""

    async def restart(self, grace: float = 1.0) -> None:
        await workers.stop(grace=grace)
        await workers.start()


@pytest.fixture
async def job_db(db_url: str, config_dir: Any) -> AsyncIterator[None]:
    """Migrated test database and loaded settings, without the app or the worker lanes."""
    engine = init_engine(db_url)
    try:
        await migrate.upgrade_to_head(engine)
        await settings_service.init(load_sections())
        yield
    finally:
        await events.bus.drain()  # handlers a test started use this engine (issue #82)
        await recommend.stop()  # so does the debounced refresh a handler left behind (issue #89)
        await dispose_engine(engine)


@pytest.fixture
async def job_runner(job_db: None) -> AsyncIterator[JobRunner]:
    """Starts the worker lanes against the test database and stops them afterwards."""
    await workers.start()
    try:
        yield JobRunner()
    finally:
        await workers.stop(grace=1.0)

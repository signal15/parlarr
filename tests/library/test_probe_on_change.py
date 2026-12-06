"""Probe on change (D-A3): changed media files get a low-priority probe job."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.core import events
from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.jobs.payloads import JobType
from parlarr.library import probe_on_change
from tests.plugins.app import SetupDone
from tests.plugins.jobs import wait_until
from tests.plugins.recommendations import Library, make_library, store_probe, touch

pytestmark = pytest.mark.anyio


async def probe_jobs() -> list[Job]:
    async with session_scope() as session:
        return list(await session.scalars(sa.select(Job).where(Job.type == JobType.PROBE)))


def changed(kind: str, change: str, path: str | None, id: int = 1) -> events.ItemChanged:
    return events.ItemChanged(
        kind=kind,  # type: ignore[arg-type]
        id=id,
        change=change,  # type: ignore[arg-type]
        video_path=path,
        previous_path=None,
    )


@pytest.fixture
async def subscribed(library: Library) -> AsyncIterator[Library]:
    stop = probe_on_change.start()
    yield library
    for unsubscribe in stop:
        unsubscribe()


async def handle(item: events.ItemChanged) -> None:
    await probe_on_change.on_item_changed(
        events.Event(
            type=events.EventType.LIBRARY_ITEM_CHANGED, data=item.model_dump(by_alias=True)
        )
    )


async def test_added_file_gets_a_low_priority_probe(subscribed: Library) -> None:
    video = subscribed.video("Invented Film")
    events.bus.publish(
        events.EventType.LIBRARY_ITEM_CHANGED, changed("media_file", "added", str(video))
    )

    async def enqueued() -> bool:
        return len(await probe_jobs()) == 1

    await wait_until(enqueued)
    [job] = await probe_jobs()
    assert (job.priority, job.requested_by, job.lane) == (-10, "system", "probe")
    assert (job.video_path, job.title) == (str(video), "Probe Invented Film.mkv")
    assert job.payload["languages"] == []  # the probe job uses the learning languages


async def test_current_probe_is_not_repeated(library: Library) -> None:
    video = library.video("Invented Film")
    await store_probe(video)
    await handle(changed("media_file", "updated", str(video)))
    assert await probe_jobs() == []
    touch(video)  # the file changed since it was probed
    await handle(changed("media_file", "renamed", str(video)))
    assert len(await probe_jobs()) == 1
    await handle(changed("media_file", "updated", str(video)))
    assert len(await probe_jobs()) == 1  # an active probe of the same file is reused


@pytest.mark.parametrize(
    ("kind", "change", "path"),
    [
        ("media_file", "deleted", "exists"),
        ("movie", "updated", "exists"),
        ("media_file", "added", None),
        ("media_file", "added", "missing"),
    ],
)
async def test_ignored_changes(library: Library, kind: str, change: str, path: str | None) -> None:
    video: Path | None = library.video("Invented Film") if path == "exists" else None
    if path == "missing":
        video = library.root / "Not There.mkv"
    await handle(changed(kind, change, str(video) if video else None))
    assert await probe_jobs() == []


async def test_lifespan_subscribes(app: FastAPI, setup_done: SetupDone, tmp_path: Path) -> None:
    library = await make_library(tmp_path / "media")
    video = library.video("Invented Film")
    events.bus.publish(
        events.EventType.LIBRARY_ITEM_CHANGED, changed("media_file", "added", str(video))
    )

    async def enqueued() -> bool:
        return len(await probe_jobs()) == 1

    await wait_until(enqueued)

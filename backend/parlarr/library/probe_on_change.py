"""Probe on change (D-A3): when a sync adds, changes or renames a media file, enqueue a ``probe``
job at low priority so its badges get track data. A file whose stored probe still matches its
size and mtime, or that is not reachable from here, is left alone."""

import asyncio
import logging
import os
from collections.abc import Callable
from pathlib import Path

from parlarr.core import events
from parlarr.db.models.pipeline import ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import JobType, Priority, ProbePayload, RequestedBy

log = logging.getLogger(__name__)


async def _stale(video_path: str) -> bool:
    try:
        stat = await asyncio.to_thread(os.stat, video_path)
    except OSError:
        log.debug("not probing %s: the file is not reachable", Path(video_path).name)
        return False
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, video_path)
    return row is None or (row.size, row.mtime_ns) != (stat.st_size, stat.st_mtime_ns)


async def on_item_changed(event: events.Event) -> None:
    data = event.data
    path = data.get("videoPath")
    if data.get("kind") != "media_file" or data.get("change") == "deleted" or not path:
        return
    if await _stale(str(path)):
        await queue.enqueue(
            JobType.PROBE,
            ProbePayload(video_path=str(path)),
            title=f"Probe {Path(str(path)).name}",
            requested_by=RequestedBy.SYSTEM,
            priority=Priority.LOW,
        )


def start() -> list[Callable[[], None]]:
    """Subscribe to ``library.item_changed``; returns the unsubscribe function."""
    return [events.bus.on(events.EventType.LIBRARY_ITEM_CHANGED, on_item_changed)]

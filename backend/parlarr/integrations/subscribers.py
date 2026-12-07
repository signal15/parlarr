"""Event subscribers that call outbound integrations (02-contracts.md section 11.6).

PR-12: ``output.written`` → rescan the title in its Sonarr/Radarr instance, so the app notices the
new sidecar, debounced 30 s per title and only for enabled connections with
``rescan_after_write``.

PR-13: ``output.written`` → one ``refresh_path`` per enabled media server (the video path mapped
with the connection's ``path_mappings``); ``job.completed``/``job.failed`` of generate jobs,
``budget.cap_reached`` and ``recommendations.new`` → every enabled notification connection whose
toggle is on. Notifications name files only by their file name. Failures are logged and never
fail the job that triggered them.
"""

import asyncio
import logging
from collections.abc import Callable
from pathlib import PurePath
from typing import Any, cast

import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.redact import redact
from parlarr.db.models.library import MediaFile, Movie, Series
from parlarr.db.session import session_scope
from parlarr.integrations.arr import ArrConfig, RadarrClient, SonarrClient
from parlarr.integrations.connections import KINDS, ConnectionCategory, store
from parlarr.integrations.mediaservers import (
    MediaServerClient,
    MediaServerConfig,
    PlexConfig,
    server_path,
)
from parlarr.integrations.notifications import (
    Notification,
    NotificationEvent,
    NotificationEvents,
    Notifier,
    format_usd,
)

log = logging.getLogger(__name__)

DEBOUNCE_S = 30.0

type RescanKey = tuple[int, str, int]  # connection id, kind, *arr title id

_pending: dict[RescanKey, asyncio.Task[None]] = {}
_unsubscribe: list[Callable[[], None]] = []


async def start() -> None:
    """Register stored connection secrets with ``core.redact`` and subscribe."""
    await store.list()  # loading a row registers its secrets (01-architecture.md section 7)
    on = events.bus.on
    _unsubscribe.extend(
        [
            on(events.EventType.OUTPUT_WRITTEN, _on_output_written),
            on(events.EventType.OUTPUT_WRITTEN, _refresh_media_servers),
            on(events.EventType.JOB_COMPLETED, _on_job_finished),
            on(events.EventType.JOB_FAILED, _on_job_finished),
            on(events.EventType.BUDGET_CAP_REACHED, _on_budget_cap),
            on(events.EventType.RECOMMENDATIONS_NEW, _on_recommendations),
        ]
    )


async def stop() -> None:
    """Unsubscribe and drop pending rescans (the apps rescan on their own schedule anyway)."""
    for unsubscribe in _unsubscribe:
        unsubscribe()
    _unsubscribe.clear()
    tasks = list(_pending.values())
    _pending.clear()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _rescan_key(video_path: str) -> RescanKey | None:
    async with session_scope() as session:
        found = (
            await session.execute(
                sa.select(MediaFile.connection_id, Series.arr_id, Movie.arr_id)
                .outerjoin(Series, Series.id == MediaFile.series_id)
                .outerjoin(Movie, Movie.id == MediaFile.movie_id)
                .where(MediaFile.path == video_path)
            )
        ).first()
    if found is None:
        return None
    connection_id, series_arr_id, movie_arr_id = found
    row = await store.get(connection_id)
    config = row.config
    if not row.enabled or not isinstance(config, ArrConfig) or not config.rescan_after_write:
        return None
    if row.kind == "sonarr" and series_arr_id is not None:
        return connection_id, row.kind, series_arr_id
    if row.kind == "radarr" and movie_arr_id is not None:
        return connection_id, row.kind, movie_arr_id
    return None


async def _on_output_written(event: events.Event) -> None:
    key = await _rescan_key(str(event.data["videoPath"]))
    if key is not None and key not in _pending:
        _pending[key] = asyncio.create_task(_rescan_later(key))


async def _rescan_later(key: RescanKey) -> None:
    await asyncio.sleep(DEBOUNCE_S)
    _pending.pop(key, None)  # outputs written from now on schedule another rescan
    connection_id, kind, arr_id = key
    try:
        row = await store.get(connection_id)
        config = row.config
        if not row.enabled or not isinstance(config, ArrConfig):
            return
        client = SonarrClient(config) if kind == "sonarr" else RadarrClient(config)
        try:
            if isinstance(client, SonarrClient):
                await client.rescan_series(arr_id)
            else:
                await client.rescan_movie(arr_id)
        finally:
            await client.aclose()
        log.info("asked %s to rescan title %d", row.name, arr_id)
    except Exception as exc:
        log.warning(
            "rescan of title %d on connection %d failed: %s",
            arr_id,
            connection_id,
            redact(str(exc))[:200],
        )


# --- media servers (PR-13) ---


async def _refresh_media_servers(event: events.Event) -> None:
    video_path = str(event.data["videoPath"])
    rows = await store.list(category=ConnectionCategory.MEDIA_SERVER, enabled_only=True)
    await asyncio.gather(
        *(_refresh(row.id, row.name, row.kind, row.config, video_path) for row in rows)
    )


async def _refresh(connection_id: int, name: str, kind: str, config: Any, video_path: str) -> None:
    if not isinstance(config, MediaServerConfig | PlexConfig):
        return
    client = cast(MediaServerClient, KINDS[kind].factory(config))  # media-server kinds only
    try:
        await client.refresh_path(server_path(video_path, config))
        log.info("asked %s to refresh %s", name, PurePath(video_path).name)
    except Exception as exc:
        log.warning(
            "refresh of %s on connection %d failed: %s",
            PurePath(video_path).name,
            connection_id,
            redact(str(exc))[:200],
        )
    finally:
        await client.aclose()


# --- notifications (PR-13) ---


def _file_names(text: str | None, video_path: str | None) -> str:
    """``text`` with the video's full path (and its folder) reduced to the file name."""
    text = text or ""
    if video_path:
        path = PurePath(video_path)
        text = text.replace(str(path), path.name).replace(str(path.parent), "…")
    return text


async def notify(notification: Notification) -> None:
    """Send to every enabled notification connection whose toggle for the event is on."""
    rows = await store.list(category=ConnectionCategory.NOTIFICATION, enabled_only=True)

    async def one(connection_id: int, name: str, kind: str, config: Any) -> None:
        if not isinstance(config, NotificationEvents) or not config.wants(notification.event):
            return
        notifier = cast(Notifier, KINDS[kind].factory(config))  # notification kinds only
        try:
            await notifier.send(notification)
        except Exception as exc:
            log.warning(
                "notification via %s (connection %d) failed: %s",
                name,
                connection_id,
                redact(str(exc))[:200],
            )
        finally:
            await notifier.aclose()

    await asyncio.gather(*(one(r.id, r.name, r.kind, r.config) for r in rows))


async def _on_job_finished(event: events.Event) -> None:
    job = event.data["job"]
    if job.get("type") != "generate":
        return
    video_path = job.get("videoPath")
    title = _file_names(str(job.get("title") or ""), video_path)
    cost = job.get("costUsd")
    if event.type is events.EventType.JOB_COMPLETED:
        spent = f" (cost {format_usd(cost)})" if cost else ""
        notification = Notification(
            event=NotificationEvent.JOB_COMPLETED,
            title=f"Subtitles ready: {title}",
            message=f"Learning subtitles for {title} are ready{spent}.",
            job_id=job.get("id"),
            cost_usd=cost,
        )
    else:
        reason = _file_names(job.get("errorMessage"), video_path) or "unknown error"
        notification = Notification(
            event=NotificationEvent.JOB_FAILED,
            title=f"Subtitles failed: {title}",
            message=f"Generating subtitles for {title} failed: {reason}",
            job_id=job.get("id"),
            cost_usd=cost,
        )
    await notify(notification)


_SCOPES = {
    "job": "the cost limit of one job",
    "daily": "the daily budget",
    "monthly": "the monthly budget",
    "price_unknown": "a model without a known price",
}


async def _on_budget_cap(event: events.Event) -> None:
    data = event.data
    limit, estimate = data.get("limitUsd"), data.get("estimateUsd")
    spent = float(data.get("spentUsd") or 0)
    scope = _SCOPES.get(str(data.get("scope")), "a budget cap")
    if data.get("model"):  # price_unknown names the model without a price
        scope += f" ({data['model']})"
    message = f"Jobs are paused because of {scope}: {format_usd(spent)} spent"
    if limit is not None:
        message += f" of {format_usd(limit)}"
    if estimate:  # a zero estimate did not trip the cap
        message += f", and the next step's estimate of {format_usd(estimate)} would go over it"
    message += "."
    if data.get("jobTitle"):
        message += f" Paused job: {data['jobTitle']}."
    await notify(
        Notification(
            event=NotificationEvent.BUDGET_CAP,
            title="Budget cap reached",
            message=message,
            job_id=data.get("jobId"),
            cost_usd=spent,
        )
    )


async def _on_recommendations(event: events.Event) -> None:
    data = event.data
    count = int(data.get("count") or 0)
    if count <= 0:
        return
    names = ", ".join(str(item.get("title")) for item in data.get("items", [])[:5])
    message = f"{count} new title(s) are recommended for learning subtitles"
    await notify(
        Notification(
            event=NotificationEvent.NEW_RECOMMENDATIONS,
            title="New recommendations",
            message=f"{message}: {names}." if names else f"{message}.",
        )
    )

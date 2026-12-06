"""Sonarr and Radarr webhook handling (02-contracts.md section 15.1).

Import and Rename run a single-item sync in the request; file and title deletes remove the rows
named by the payload. Every file path in the payload is mapped and must resolve inside the library
roots, otherwise the request answers 422 ``path_not_allowed`` (logged with the file name only).
Handling is idempotent: replaying a payload leaves the same rows.

Parlarr's own outputs follow the events (PR-13, 01-architecture.md section 5 steps 5-6): Rename
moves unmodified outputs to the new base name (a user-edited output keeps its name and is only
unregistered); file and title deletes delete own unmodified outputs when
``delete_outputs_with_media`` is on and the delete is not an upgrade (an upgrade leaves them,
and they show as out of date).
"""

import asyncio
import logging
from pathlib import Path, PurePath
from typing import Literal, cast
from urllib.parse import urlsplit

import sqlalchemy as sa

from parlarr.core import events
from parlarr.core.errors import ValidationFailed
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathNotAllowedError
from parlarr.db.models.library import Episode, MediaFile
from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.integrations.arr import ArrConfig
from parlarr.integrations.connections import ConnectionRow, store
from parlarr.integrations.webhooks import (
    ArrWebhookPayload,
    RadarrWebhookPayload,
    SonarrWebhookPayload,
    WebhookFile,
    WebhookRenamedFile,
)
from parlarr.library.sync import MediaPaths, SyncResult, library_sync, media_paths
from parlarr.pipeline.outputs import delete_output, rename_outputs, sha256_of
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

type ArrKind = Literal["sonarr", "radarr"]
type Action = Literal["queued", "synced", "renamed", "deleted", "ignored", "test"]

HANDLED: dict[ArrKind, dict[str, Action]] = {
    "sonarr": {
        "Download": "synced",
        "Rename": "renamed",
        "EpisodeFileDelete": "deleted",
        "SeriesDelete": "deleted",
    },
    "radarr": {
        "Download": "synced",
        "Rename": "renamed",
        "MovieFileDelete": "deleted",
        "MovieDelete": "deleted",
    },
}


class WebhookResult(CamelModel):
    accepted: bool
    event_type: str
    action: Action
    job_ids: list[int]
    message: str


def _origin(url: str) -> tuple[str, str | None, int | None, str]:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    try:
        port = parts.port or {"http": 80, "https": 443}.get(scheme)
    except ValueError:
        port = None
    return scheme, parts.hostname, port, parts.path.rstrip("/")


async def match_connection(kind: ArrKind, payload: ArrWebhookPayload) -> ConnectionRow:
    """By ``applicationUrl``, then ``instanceName`` (the connection's name), else the only
    enabled connection of that kind; otherwise 422 ``unknown_instance``."""
    rows = await store.list(kind=kind, enabled_only=True)
    if payload.application_url:
        wanted = _origin(payload.application_url)
        found = [r for r in rows if _origin(_config(r).base_url) == wanted]
        if len(found) == 1:
            return found[0]
    if payload.instance_name:
        found = [r for r in rows if r.name.casefold() == payload.instance_name.casefold()]
        if len(found) == 1:
            return found[0]
    if len(rows) == 1:
        return rows[0]
    raise ValidationFailed(
        f"no single enabled {kind.title()} connection matches this webhook; set the "
        f"{kind.title()} instance name or application URL to match one connection",
        code="unknown_instance",
    )


def _config(row: ConnectionRow) -> ArrConfig:
    return cast(ArrConfig, row.config)


def _payload_paths(payload: SonarrWebhookPayload | RadarrWebhookPayload) -> list[str]:
    files: list[WebhookFile] = payload.deleted_file_list()
    if isinstance(payload, SonarrWebhookPayload):
        files += [f for f in (payload.episode_file,) if f is not None]
        renamed = payload.renamed_episode_files
    else:
        files += [f for f in (payload.movie_file,) if f is not None]
        renamed = payload.renamed_movie_files
    paths = [f.path for f in files if f.path]
    for file in renamed:
        paths += [p for p in (file.path, file.previous_path) if p]
    return paths


async def _check_paths(kind: ArrKind, payload: SonarrWebhookPayload | RadarrWebhookPayload) -> None:
    paths, remotes = await media_paths(), _payload_paths(payload)
    allowed = await asyncio.to_thread(paths.allowed, remotes)  # file system calls
    for path, ok in zip(remotes, allowed, strict=True):
        if not ok:
            log.warning(
                "%s webhook %s: %s is outside the library roots",
                kind,
                payload.event_type,
                PurePath(path).name,
            )
            raise ValidationFailed(
                "A file path is outside the library roots", code="path_not_allowed"
            )


async def _publish_imported(
    row: ConnectionRow, kind: Literal["episode", "movie"], file: WebhookFile | None, upgrade: bool
) -> int:
    """``media.imported`` for the imported file, if the sync stored it; returns 1 or 0."""
    if file is None or file.id is None:
        return 0
    async with session_scope() as session:
        media_file = await session.scalar(
            sa.select(MediaFile).where(
                MediaFile.connection_id == row.id,
                MediaFile.kind == kind,
                MediaFile.arr_file_id == file.id,
            )
        )
        if media_file is None:
            return 0
        if kind == "movie":
            title_id = media_file.movie_id
        else:
            title_id = await session.scalar(
                sa.select(Episode.id)
                .where(Episode.media_file_id == media_file.id)
                .order_by(Episode.season_number, Episode.episode_number)
                .limit(1)
            )
    if title_id is None:
        return 0
    events.bus.publish(
        events.EventType.MEDIA_IMPORTED,
        events.MediaImported(
            connection_id=row.id,
            media_file_id=media_file.id,
            video_path=media_file.path,
            title_kind=kind,
            title_id=title_id,
            is_upgrade=upgrade,
        ),
    )
    return 1


def _renamed_name(path: Path, old_video: Path, new_video: Path) -> Path:
    """Where ``rename_outputs`` puts an output of ``old_video`` (same rule)."""
    name = path.name
    if name.startswith(old_video.stem):
        name = new_video.stem + name[len(old_video.stem) :]
    return new_video.parent / name


async def _rename_outputs(paths: MediaPaths, renamed: list[WebhookRenamedFile]) -> int:
    """Rename own outputs of each renamed video; returns how many files moved. A user-edited
    output keeps its name and is unregistered. An output the app already renamed along with the
    video (Sonarr and Radarr rename subtitle extra files) is found under its new name."""
    moved = 0
    for file in renamed:
        if not file.path or not file.previous_path:
            continue
        old = Path(await asyncio.to_thread(paths.local, file.previous_path))
        new = Path(await asyncio.to_thread(paths.local, file.path))
        async with session_scope() as session:
            rows = await session.scalars(
                sa.select(GeneratedFile).where(GeneratedFile.video_path == str(old))
            )
            for row in rows:
                current = await asyncio.to_thread(sha256_of, Path(row.path))
                if current is None:
                    target = _renamed_name(Path(row.path), old, new)
                    if await asyncio.to_thread(sha256_of, target) == row.sha256:
                        row.path, row.video_path = str(target), str(new)  # done: skip below
                        moved += 1
                elif current != row.sha256:
                    log.warning(
                        "%s was edited; it keeps its name and is unregistered", Path(row.path).name
                    )
                    await session.delete(row)
            await session.flush()
            moved += len(await rename_outputs(old, new, session))
    return moved


async def _delete_outputs(video_filter: sa.ColumnElement[bool]) -> int:
    """Delete own unmodified outputs of the matching videos; edited ones are unregistered."""
    deleted = 0
    async with session_scope() as session:
        ids = list(await session.scalars(sa.select(GeneratedFile.id).where(video_filter)))
        for file_id in ids:
            deleted += await delete_output(file_id, session)
    return deleted


async def _follow_outputs(
    payload: SonarrWebhookPayload | RadarrWebhookPayload, file: WebhookFile | None
) -> str:
    """Apply the event to Parlarr's outputs; returns a note for the webhook message."""
    paths = await media_paths()
    event = payload.event_type
    if event == "Rename":
        renamed = (
            payload.renamed_episode_files
            if isinstance(payload, SonarrWebhookPayload)
            else payload.renamed_movie_files
        )
        moved = await _rename_outputs(paths, list(renamed))
        return f"; {moved} output(s) renamed" if moved else ""
    if event not in ("EpisodeFileDelete", "MovieFileDelete", "SeriesDelete", "MovieDelete"):
        return ""
    settings = get_service().get_cached(MediaManagementSettings)
    if not settings.delete_outputs_with_media or payload.delete_reason == "upgrade":
        return ""
    if event in ("SeriesDelete", "MovieDelete"):
        if payload.deleted_files is not True:  # the app kept the files on disk
            return ""
        if isinstance(payload, SonarrWebhookPayload):
            folder = payload.series.path if payload.series else None
        else:
            folder = payload.movie.folder_path if payload.movie else None
        if not folder:
            return ""
        try:
            local = await asyncio.to_thread(paths.local, folder)
        except PathNotAllowedError:
            log.warning("%s webhook: %s is outside the library roots", event, PurePath(folder).name)
            return ""
        prefix = local.rstrip("/") + "/"
        video_filter = GeneratedFile.video_path.startswith(prefix, autoescape=True)
    elif file is not None and file.path:
        video_filter = GeneratedFile.video_path == await asyncio.to_thread(paths.local, file.path)
    else:
        return ""
    deleted = await _delete_outputs(video_filter)
    return f"; {deleted} output(s) deleted" if deleted else ""


def _summary(result: SyncResult) -> str:
    text = f"{result.added} added, {result.updated} updated, {result.removed} removed"
    return (
        f"{text}; {len(result.errors)} error(s): {'; '.join(result.errors[:3])}"
        if result.errors
        else text
    )


async def handle(
    kind: ArrKind, payload: SonarrWebhookPayload | RadarrWebhookPayload
) -> WebhookResult:
    event = payload.event_type
    if event == "Test":
        return WebhookResult(
            accepted=True, event_type=event, action="test", job_ids=[], message="Test received"
        )
    action = HANDLED[kind].get(event)
    if action is None:
        return WebhookResult(
            accepted=False,
            event_type=event,
            action="ignored",
            job_ids=[],
            message=f"{event} events are not used",
        )
    row = await match_connection(kind, payload)
    await _check_paths(kind, payload)
    file_kind: Literal["episode", "movie"]
    if isinstance(payload, SonarrWebhookPayload):
        title_id = payload.series.id if payload.series else None
        file, file_kind = payload.episode_file, "episode"
    else:
        title_id = payload.movie.id if payload.movie else None
        file, file_kind = payload.movie_file, "movie"
    if title_id is None:
        raise ValidationFailed(
            f"the {event} payload names no {'series' if kind == 'sonarr' else 'movie'}"
        )
    imported = 0
    if action in ("synced", "renamed"):
        sync = library_sync.sync_series if kind == "sonarr" else library_sync.sync_movie
        result = await sync(row.id, title_id)
        if action == "synced":
            imported = await _publish_imported(row, file_kind, file, payload.is_upgrade)
    elif event in ("SeriesDelete", "MovieDelete"):
        result = await library_sync.delete_title(row.id, kind, title_id)
    elif file is not None and file.id is not None:
        result = await library_sync.delete_file(row.id, file_kind, file.id)
    else:
        raise ValidationFailed(f"the {event} payload names no file")
    message = f"{row.name}: {_summary(result)}"
    if imported:
        message += "; import published"
    message += await _follow_outputs(payload, file)
    return WebhookResult(
        accepted=True, event_type=event, action=action, job_ids=[], message=message
    )

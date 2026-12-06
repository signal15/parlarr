"""Library sync from Sonarr and Radarr (spec section 7, 02-contracts.md section 12).

Full sync refetches everything. Incremental sync refetches the title list and compares each
title with its row: changed metadata is written, and episodes and files are refetched only for
titles whose fingerprint changed (file statistics, the movie file, and the library roots and path
mappings, so fixing a mapping picks up the files it rejected before), and for Sonarr series with
a stored file that is gone from disk (a rename leaves the series statistics unchanged). The
scheduled sync turns full once a day for what incremental sync cannot see (a same-size upgrade,
a mediaInfo refresh). Only changed rows are written, and ``library.item_changed`` is published
per change after the commit.

Every file path is mapped with ``media_management.path_mappings`` and must resolve inside
``media_management.library_roots`` (01-architecture.md section 8); other files are reported in
``SyncResult.errors`` and not stored.
"""

import asyncio
import hashlib
import json
import logging
import os
import time
import weakref
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Literal, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.errors import NotFound, ValidationFailed
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathMapping, PathNotAllowedError, map_to_local, resolve_within
from parlarr.db.base import utcnow
from parlarr.db.models.library import Episode, MediaFile, Movie, Season, Series
from parlarr.db.session import session_scope
from parlarr.integrations.arr import (
    ArrConfig,
    ArrError,
    ArrFile,
    RadarrClient,
    RadarrMovie,
    SonarrClient,
    SonarrEpisode,
    SonarrSeries,
    image_url,
    languages_of,
    rating_of,
    runtime_ms,
)
from parlarr.integrations.connections import ConnectionCategory, ConnectionRow, store
from parlarr.jobs.context import JobContext
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

ARR_KINDS = ("sonarr", "radarr")
FULL_SYNC_INTERVAL_S = 24 * 3600  # scheduled syncs turn full when the last full one is older
MAX_ERRORS = 50
NO_ROOTS = "no library roots are configured (Settings → Media Management), so no files were stored"

type ItemKind = Literal["movie", "series", "episode", "media_file"]
type Change = Literal["added", "updated", "deleted", "renamed"]


class SyncResult(CamelModel):
    added: int
    updated: int
    removed: int
    errors: list[str]


# --- paths ---


@dataclass(frozen=True)
class MediaPaths:
    """``media_management.library_roots`` and ``path_mappings`` (PR-10's section; while it does
    not exist there are no roots, so every file is rejected)."""

    roots: list[str]
    mappings: list[PathMapping]

    def mapped(self, remote: str) -> str:
        return map_to_local(remote, self.mappings)

    def local(self, remote: str) -> str:
        """Mapped and resolved inside the roots; raises ``PathNotAllowedError``."""
        return str(resolve_within(self.mapped(remote), self.roots))

    def allowed(self, remotes: Sequence[str]) -> list[bool]:
        """Whether each path resolves inside the roots. Resolving symlinks touches the file
        system, which may be a hung network share: call it through ``asyncio.to_thread``."""
        result = []
        for remote in remotes:
            try:
                self.local(remote)
                result.append(True)
            except PathNotAllowedError:
                result.append(False)
        return result

    @property
    def key(self) -> list[Any]:
        return [self.roots, [[m.remote, m.local] for m in self.mappings]]


def _mapping(item: Any) -> PathMapping:
    if isinstance(item, Mapping):
        return PathMapping(str(item["remote"]), str(item["local"]))
    return PathMapping(str(item.remote), str(item.local))


async def media_paths() -> MediaPaths:
    try:
        section = await get_service().get_by_name("media_management")
    except NotFound:
        return MediaPaths([], [])
    return MediaPaths(
        [str(root) for root in getattr(section, "library_roots", [])],
        [_mapping(m) for m in getattr(section, "path_mappings", [])],
    )


# --- bookkeeping ---


@dataclass
class _Result:
    added: int = 0
    updated: int = 0
    removed: int = 0
    errors: list[str] = field(default_factory=list)
    dropped: int = 0
    no_roots: set[str] = field(default_factory=set)  # connection names

    def error(self, message: str) -> None:
        if len(self.errors) < MAX_ERRORS:
            self.errors.append(message)
        else:
            self.dropped += 1

    def model(self) -> SyncResult:
        errors = [*self.errors, *(f"{name}: {NO_ROOTS}" for name in sorted(self.no_roots))]
        if self.dropped:
            errors.append(f"... and {self.dropped} more errors")
        return SyncResult(
            added=self.added, updated=self.updated, removed=self.removed, errors=errors
        )


@dataclass
class _Changes:
    """Changes of one transaction, published (and counted) after it commits."""

    items: list[events.ItemChanged] = field(default_factory=list)

    def add(
        self,
        kind: ItemKind,
        id: int,
        change: Change,
        video_path: str | None = None,
        previous_path: str | None = None,
    ) -> None:
        self.items.append(
            events.ItemChanged(
                kind=kind, id=id, change=change, video_path=video_path, previous_path=previous_path
            )
        )

    def publish(self, result: _Result) -> None:
        for item in self.items:
            if item.change == "added":
                result.added += 1
            elif item.change == "deleted":
                result.removed += 1
            else:
                result.updated += 1
            events.bus.publish(events.EventType.LIBRARY_ITEM_CHANGED, item)


def _apply(row: Any, values: Mapping[str, Any]) -> bool:
    """Set the attributes that differ; True if any did (unchanged rows are never written)."""
    changed = False
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
            changed = True
    return changed


def _cut(value: str | None, size: int) -> str | None:
    return value[:size] if value else None


def _digest(data: Any) -> str:
    return hashlib.sha256(json.dumps(data, default=str, sort_keys=True).encode()).hexdigest()


# One lock per title, so a webhook's single-item sync and a running full sync never write the
# same title at once. Weak values: a lock disappears when nobody holds or waits for it.
_locks: weakref.WeakValueDictionary[tuple[int, str, int], asyncio.Lock] = (
    weakref.WeakValueDictionary()
)


def _lock(connection_id: int, kind: str, arr_id: int) -> asyncio.Lock:
    key = (connection_id, kind, arr_id)
    lock = _locks.get(key)
    if lock is None:
        lock = _locks[key] = asyncio.Lock()
    return lock


# --- values built from *arr resources ---


def _title_values(
    item: SonarrSeries | RadarrMovie,
    tags: Mapping[int, str],
    profiles: Mapping[int, str],
    paths: MediaPaths,
) -> dict[str, Any]:
    rating = rating_of(item)
    original = item.original_language.name if item.original_language else None
    language = get_language(original) if original else None
    title = item.title or f"#{item.id}"
    values: dict[str, Any] = {
        "tmdb_id": item.tmdb_id or None,
        "imdb_id": _cut(item.imdb_id, 16),
        "title": title[:512],
        "sort_title": (item.sort_title or title.lower())[:512],
        "year": item.year or None,
        "path": paths.mapped(item.path or ""),
        "original_language": language.code if language else None,
        "monitored": item.monitored,
        "status": _cut(item.status, 32),
        "genres": list(item.genres),
        "tags": [tags[t] for t in item.tags if t in tags],
        "rating": rating.value if rating else None,
        "votes": rating.votes if rating else None,
        "quality_profile": _cut(profiles.get(item.quality_profile_id or -1), 128),
        "overview": item.overview,
        "poster_url": image_url(item, "poster"),
        "fanart_url": image_url(item, "fanart"),
        "added_at": item.added,
    }
    if isinstance(item, SonarrSeries):
        values |= {"tvdb_id": item.tvdb_id or None, "network": _cut(item.network, 128)}
    else:
        values |= {
            "studio": _cut(item.studio, 128),
            "popularity": item.popularity,
            "has_file": item.has_file,
        }
    return values


def _file_values(file: ArrFile, local: str) -> dict[str, Any]:
    info = file.media_info
    quality = file.quality.quality.name if file.quality and file.quality.quality else None
    return {
        "path": local,
        "size": file.size or 0,
        "quality": _cut(quality, 64),
        "audio_languages": languages_of(info.audio_languages) if info else [],
        "subtitle_languages": languages_of(info.subtitles) if info else [],
        "runtime_ms": runtime_ms(info.run_time) if info else None,
        "date_added": file.date_added,
    }


def _fingerprint(item: SonarrSeries | RadarrMovie, paths: MediaPaths) -> str:
    if isinstance(item, SonarrSeries):
        stats = item.statistics
        data: list[Any] = [
            item.path,
            stats.model_dump() if stats else None,
            [(s.season_number, s.monitored) for s in item.seasons],
        ]
    else:
        file = item.movie_file.model_dump(mode="json") if item.movie_file else None
        data = [item.path, item.has_file, item.movie_file_id, file]
    return _digest([data, paths.key])


def _locate(files: list[ArrFile], paths: MediaPaths) -> dict[int, tuple[ArrFile, str | None]]:
    """Local real path of each file, None when it is outside the roots (runs in a thread:
    resolving symlinks touches the file system, which may be a slow network share)."""
    located: dict[int, tuple[ArrFile, str | None]] = {}
    for file in files:
        try:
            located[file.id] = (file, paths.local(file.path or ""))
        except PathNotAllowedError:
            located[file.id] = (file, None)
    return located


def _tag_match(
    item: SonarrSeries | RadarrMovie, tags: Mapping[int, str], wanted: list[str]
) -> bool:
    if not wanted:
        return True
    labels = {tags[t].casefold() for t in item.tags if t in tags}
    return any(w.casefold() in labels for w in wanted)


@dataclass
class _Snapshot:
    id: int
    fingerprint: str | None
    values: dict[str, Any]


type ArrClients = SonarrClient | RadarrClient


class LibrarySync:
    def __init__(self) -> None:
        # Monotonic time of the last full sync of every connection. In memory only: after a
        # restart the first scheduled sync is a full one.
        self.last_full_at: float | None = None

    def full_due(self) -> bool:
        """True when no full sync of every connection ran in the last 24 hours. Incremental
        sync cannot see a same-size upgrade or a mediaInfo refresh of a Sonarr file (the
        series statistics stay the same), so the scheduled task makes one sync a day full."""
        last = self.last_full_at
        return last is None or time.monotonic() - last >= FULL_SYNC_INTERVAL_S

    async def sync(
        self, connection_id: int | None, *, full: bool, ctx: JobContext | None = None
    ) -> SyncResult:
        """Incremental: refetch the title list; refetch episodes/files only for titles whose
        fingerprint changed. Full: refetch everything. Paths mapped and resolved
        (01-architecture §8); unmappable files are skipped with an error entry. Publishes
        library.item_changed per change."""
        if connection_id is None:
            rows = await store.list(category=ConnectionCategory.LIBRARY, enabled_only=True)
            rows = [r for r in rows if r.kind in ARR_KINDS and _config(r).sync_enabled]
        else:
            rows = [await _arr_row(connection_id)]
        events.bus.publish(
            events.EventType.LIBRARY_SYNC_STARTED,
            events.SyncStarted(connection_id=connection_id, full=full),
        )
        result, paths = _Result(), await media_paths()
        for index, row in enumerate(rows):
            share = (index / len(rows), 1 / len(rows))
            try:
                await self._sync_connection(
                    row, full=full, paths=paths, result=result, ctx=ctx, share=share
                )
            except ArrError as exc:
                result.error(f"{row.name}: {exc.message}")
        final = result.model()
        if connection_id is None and full:
            self.last_full_at = time.monotonic()
        events.bus.publish(
            events.EventType.LIBRARY_SYNC_FINISHED,
            events.SyncFinished(connection_id=connection_id, **final.model_dump()),
        )
        return final

    async def sync_series(self, connection_id: int, arr_series_id: int) -> SyncResult:
        return await self._sync_one(connection_id, "sonarr", arr_series_id)

    async def sync_movie(self, connection_id: int, arr_movie_id: int) -> SyncResult:
        return await self._sync_one(connection_id, "radarr", arr_movie_id)

    # --- internals ---

    async def _sync_one(self, connection_id: int, kind: str, arr_id: int) -> SyncResult:
        row = await _arr_row(connection_id, kind)
        result, paths = _Result(), await media_paths()
        client = _client(row)
        model: type[Series | Movie] = Series if kind == "sonarr" else Movie
        try:
            try:
                if isinstance(client, SonarrClient):
                    item: SonarrSeries | RadarrMovie = await client.series_by_id(arr_id)
                else:
                    item = await client.movie(arr_id)
            except ArrError as exc:
                if exc.code != "not_found":
                    raise
                await self._remove_titles(model, row.id, [arr_id], result)
                return result.model()
            tags = await client.tags()
            if not _tag_match(item, tags, _config(row).tags_filter):
                await self._remove_titles(model, row.id, [arr_id], result)
                return result.model()
            profiles = await client.quality_profiles()
            await self._sync_title(client, row, item, tags, profiles, paths, None, True, result)
        finally:
            await client.aclose()
        return result.model()

    async def _sync_connection(
        self,
        row: ConnectionRow,
        *,
        full: bool,
        paths: MediaPaths,
        result: _Result,
        ctx: JobContext | None,
        share: tuple[float, float],
    ) -> None:
        client = _client(row)
        try:
            tags, profiles = await client.tags(), await client.quality_profiles()
            items: Sequence[SonarrSeries | RadarrMovie] = (
                await client.series() if isinstance(client, SonarrClient) else await client.movies()
            )
            wanted = [i for i in items if _tag_match(i, tags, _config(row).tags_filter)]
            model: type[Series | Movie] = Series if row.kind == "sonarr" else Movie
            snapshots = await _snapshots(model, row.id)
            # A Sonarr rename changes neither the series path nor its statistics, so the
            # fingerprint stays the same: refetch the series whose stored files are gone.
            missing = await _missing_files(row.id) if model is Series and not full else set()
            for index, item in enumerate(wanted):
                if ctx is not None:
                    await ctx.checkpoint()
                    done = index / max(1, len(wanted))
                    ctx.progress(
                        stage="sync",
                        stage_progress=share[0] + share[1] * done,
                        overall=share[0] + share[1] * done,
                        message=f"{row.name}: {item.title or item.id}",
                        done=index,
                        total=len(wanted),
                    )
                try:
                    await self._sync_title(
                        client,
                        row,
                        item,
                        tags,
                        profiles,
                        paths,
                        snapshots.get(item.id),
                        full or item.id in missing,
                        result,
                    )
                except ArrError as exc:  # one title failed; the others still sync
                    result.error(f"{row.name}: {item.title or item.id}: {exc.message}")
            gone = set(snapshots) - {i.id for i in wanted}
            await self._remove_titles(model, row.id, gone, result)
        finally:
            await client.aclose()

    async def _sync_title(
        self,
        client: ArrClients,
        row: ConnectionRow,
        item: SonarrSeries | RadarrMovie,
        tags: Mapping[int, str],
        profiles: Mapping[int, str],
        paths: MediaPaths,
        snapshot: _Snapshot | None,
        full: bool,
        result: _Result,
    ) -> None:
        values = _title_values(item, tags, profiles, paths)
        fingerprint = _fingerprint(item, paths)
        async with _lock(row.id, row.kind, item.id):
            if snapshot is not None and not full and snapshot.fingerprint == fingerprint:
                if snapshot.values != values:
                    await self._write_title(row, item, values, None, None, result)
                return
            episodes: list[SonarrEpisode] = []
            files: list[ArrFile] = []
            if isinstance(client, SonarrClient):
                episodes = await client.episodes(item.id)
                files = list(await client.episode_files(item.id))
            elif isinstance(item, RadarrMovie) and item.has_file:
                if item.movie_file is None:  # not in the list answer: ask for the movie
                    item = await client.movie(item.id)
                files = [item.movie_file] if item.movie_file else []
            located = await asyncio.to_thread(_locate, files, paths)  # file system calls
            for file, local in located.values():
                if local is None and not paths.roots:
                    result.no_roots.add(row.name)
                elif local is None:
                    result.error(
                        f"{row.name}: {values['title']}: {PurePath(file.path or '').name} is "
                        "outside the library roots (check the path mappings)"
                    )
            values["fingerprint"] = fingerprint
            await self._write_title(row, item, values, episodes, located, result)

    async def _write_title(
        self,
        row: ConnectionRow,
        item: SonarrSeries | RadarrMovie,
        values: dict[str, Any],
        episodes: list[SonarrEpisode] | None,
        located: Mapping[int, tuple[ArrFile, str | None]] | None,
        result: _Result,
    ) -> None:
        """One transaction: the title row and, when ``located`` is given, its files, episodes
        and seasons."""
        model: type[Series | Movie] = Series if row.kind == "sonarr" else Movie
        changes = _Changes()
        kind: ItemKind = "series" if model is Series else "movie"
        async with session_scope() as session:
            title: Series | Movie | None = await session.scalar(
                sa.select(model).where(model.connection_id == row.id, model.arr_id == item.id)
            )
            if title is None:
                title = model(connection_id=row.id, arr_id=item.id, synced_at=utcnow(), **values)
                session.add(title)
                await session.flush()
                changes.add(kind, title.id, "added")
            elif _apply(title, values):
                title.synced_at = utcnow()
                changes.add(kind, title.id, "updated")
            if located is not None:
                stored = await self._write_files(session, row, title, located, changes, result)
                if isinstance(title, Series):
                    await self._write_episodes(session, title, episodes or [], stored, changes)
                    await self._write_seasons(session, title, item)
        changes.publish(result)

    async def _write_files(
        self,
        session: AsyncSession,
        row: ConnectionRow,
        title: Series | Movie,
        located: Mapping[int, tuple[ArrFile, str | None]],
        changes: _Changes,
        result: _Result,
    ) -> dict[int, MediaFile]:
        """Store the files whose paths resolved inside the roots; returns arr file id → row."""
        file_kind = "episode" if isinstance(title, Series) else "movie"
        owner = MediaFile.series_id if isinstance(title, Series) else MediaFile.movie_id
        resolved = {i: (file, local) for i, (file, local) in located.items() if local is not None}
        existing = {
            f.arr_file_id: f
            for f in await session.scalars(
                sa.select(MediaFile).where(
                    MediaFile.connection_id == row.id,
                    MediaFile.kind == file_kind,
                    sa.or_(owner == title.id, MediaFile.arr_file_id.in_(list(located))),
                )
            )
        }
        # Deletions first: an upgrade often puts a new file id at the old file's path.
        for arr_file_id, media_file in list(existing.items()):
            if arr_file_id not in resolved:
                changes.add("media_file", media_file.id, "deleted", media_file.path)
                await session.delete(media_file)
                del existing[arr_file_id]
        await session.flush()
        # Path → id of the row holding it (0 for a row added below), to refuse duplicates.
        query = sa.select(MediaFile.path, MediaFile.id).where(
            MediaFile.path.in_([local for _, local in resolved.values()])
        )
        taken: dict[str, int] = dict((await session.execute(query)).all())
        stored: dict[int, MediaFile] = {}
        added: list[MediaFile] = []
        for arr_file_id, (file, local) in resolved.items():
            current = existing.get(arr_file_id)
            holder = taken.get(local)
            if holder is not None and holder != (current.id if current else None):
                result.error(
                    f"{row.name}: {title.title}: {PurePath(local).name} is already in the "
                    "library from another title or connection"
                )
                continue
            taken[local] = current.id if current else 0
            values = _file_values(file, local)
            values |= {"series_id": title.id} if file_kind == "episode" else {"movie_id": title.id}
            if current is None:
                current = MediaFile(
                    connection_id=row.id,
                    arr_file_id=arr_file_id,
                    kind=file_kind,
                    synced_at=utcnow(),
                    **values,
                )
                session.add(current)
                added.append(current)
            else:
                previous = current.path
                if _apply(current, values):
                    current.synced_at = utcnow()
                    renamed = previous != local
                    if renamed and taken.get(previous) == current.id:
                        # A later file of this title moves into the path this one left (an
                        # episode reorder): free it, and flush so the unique path index sees
                        # it released before that file's UPDATE claims it.
                        del taken[previous]
                        await session.flush()
                    changes.add(
                        "media_file",
                        current.id,
                        "renamed" if renamed else "updated",
                        local,
                        previous if renamed else None,
                    )
            stored[arr_file_id] = current
        await session.flush()
        for media_file in added:
            changes.add("media_file", media_file.id, "added", media_file.path)
        return stored

    async def _write_episodes(
        self,
        session: AsyncSession,
        series: Series,
        episodes: list[SonarrEpisode],
        files: Mapping[int, MediaFile],
        changes: _Changes,
    ) -> None:
        existing = {
            e.arr_id: e
            for e in await session.scalars(sa.select(Episode).where(Episode.series_id == series.id))
        }
        added: list[Episode] = []
        for episode in episodes:
            media_file = files.get(episode.episode_file_id or 0) if episode.has_file else None
            values = {
                "season_number": episode.season_number,
                "episode_number": episode.episode_number,
                "title": _cut(episode.title, 512),
                "air_date_utc": episode.air_date_utc,
                "monitored": episode.monitored,
                "media_file_id": media_file.id if media_file else None,
            }
            current = existing.pop(episode.id, None)
            if current is None:
                current = Episode(series_id=series.id, arr_id=episode.id, **values)
                session.add(current)
                added.append(current)
            elif _apply(current, values):
                changes.add("episode", current.id, "updated")
        await session.flush()
        for current in added:
            changes.add("episode", current.id, "added")
        for gone in existing.values():
            changes.add("episode", gone.id, "deleted")
            await session.delete(gone)

    async def _write_seasons(
        self, session: AsyncSession, series: Series, item: SonarrSeries | RadarrMovie
    ) -> None:
        seasons = {s.season_number: s for s in getattr(item, "seasons", [])}
        for current in await session.scalars(
            sa.select(Season).where(Season.series_id == series.id)
        ):
            season = seasons.pop(current.season_number, None)
            if season is None:
                await session.delete(current)
            else:
                _apply(current, {"monitored": season.monitored})
        for season in seasons.values():
            session.add(
                Season(
                    series_id=series.id,
                    season_number=season.season_number,
                    monitored=season.monitored,
                )
            )

    async def _remove_titles(
        self,
        model: type[Series | Movie],
        connection_id: int,
        arr_ids: Collection[int],
        result: _Result,
    ) -> None:
        """Delete titles the app no longer lists (their files, episodes and seasons cascade)."""
        if not arr_ids:
            return
        changes = _Changes()
        kind: ItemKind = "series" if model is Series else "movie"
        owner = MediaFile.series_id if model is Series else MediaFile.movie_id
        async with session_scope() as session:
            titles = list(
                await session.scalars(
                    sa.select(model.id).where(
                        model.connection_id == connection_id, model.arr_id.in_(list(arr_ids))
                    )
                )
            )
            if not titles:
                return
            for file_id, path in await session.execute(
                sa.select(MediaFile.id, MediaFile.path).where(owner.in_(titles))
            ):
                changes.add("media_file", file_id, "deleted", path)
            await session.execute(sa.delete(model).where(model.id.in_(titles)))
            for title_id in titles:
                changes.add(kind, title_id, "deleted")
        changes.publish(result)

    async def delete_title(
        self, connection_id: int, kind: Literal["sonarr", "radarr"], arr_id: int
    ) -> SyncResult:
        """Remove a title the app deleted (webhook ``SeriesDelete``/``MovieDelete``)."""
        result = _Result()
        await self._remove_titles(
            Series if kind == "sonarr" else Movie, connection_id, [arr_id], result
        )
        return result.model()

    async def delete_file(
        self, connection_id: int, kind: Literal["episode", "movie"], arr_file_id: int
    ) -> SyncResult:
        """Remove a file the app deleted (webhook ``EpisodeFileDelete``/``MovieFileDelete``); a
        movie without files gets ``has_file`` false. Deleting twice deletes nothing twice."""
        result, changes = _Result(), _Changes()
        async with session_scope() as session:
            media_file = await session.scalar(
                sa.select(MediaFile).where(
                    MediaFile.connection_id == connection_id,
                    MediaFile.kind == kind,
                    MediaFile.arr_file_id == arr_file_id,
                )
            )
            if media_file is not None:
                changes.add("media_file", media_file.id, "deleted", media_file.path)
                movie = await session.get(Movie, media_file.movie_id or -1)
                await session.delete(media_file)
                if movie is not None and movie.has_file:
                    movie.has_file = False
                    movie.synced_at = utcnow()
                    changes.add("movie", movie.id, "updated")
        changes.publish(result)
        return result.model()


async def _arr_row(connection_id: int, kind: str | None = None) -> ConnectionRow:
    row = await store.get(connection_id)
    if row.kind not in ARR_KINDS or (kind is not None and row.kind != kind):
        raise ValidationFailed(f"connection {connection_id} is not a {kind or 'Sonarr/Radarr'} one")
    if not row.enabled:
        raise ValidationFailed(f"connection {row.name!r} is disabled")
    return row


def _config(row: ConnectionRow) -> ArrConfig:
    return cast(ArrConfig, row.config)


def _client(row: ConnectionRow) -> ArrClients:
    config = _config(row)
    return SonarrClient(config) if row.kind == "sonarr" else RadarrClient(config)


async def _missing_files(connection_id: int) -> set[int]:
    """Arr ids of the connection's series with a stored file that is no longer on disk."""
    async with session_scope() as session:
        stored = (
            await session.execute(
                sa.select(Series.arr_id, MediaFile.path)
                .join(MediaFile, MediaFile.series_id == Series.id)
                .where(Series.connection_id == connection_id)
            )
        ).all()
    # One thread call for the whole connection: a slow share must not block the event loop.
    return await asyncio.to_thread(
        lambda: {arr_id for arr_id, path in stored if not os.path.exists(path)}
    )


async def _snapshots(model: type[Series | Movie], connection_id: int) -> dict[int, _Snapshot]:
    """Current title rows of one connection, as plain values for change detection."""
    sample = model.__table__.columns.keys()
    skip = {
        "id",
        "connection_id",
        "arr_id",
        "fingerprint",
        "synced_at",
        "language_override",
        "layout_override",
        "source_priority_override",
    }
    names = [name for name in sample if name not in skip]
    async with session_scope() as session:
        query = sa.select(model).where(model.connection_id == connection_id)
        rows = cast(Sequence[Series | Movie], (await session.scalars(query)).all())
        return {
            row.arr_id: _Snapshot(row.id, row.fingerprint, {n: getattr(row, n) for n in names})
            for row in rows
        }


library_sync = LibrarySync()

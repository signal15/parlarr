"""Bazarr API client (02-contracts.md section 11.3; header ``X-API-KEY``) and the Bazarr lookup
the ``select`` stage uses (01-architecture.md section 4.4, ``bazarr`` source kind).

Endpoints follow Bazarr's API (``/api/system/status``, ``/api/episodes``, ``/api/movies`` and
their ``/subtitles`` PATCH actions, which take ``seriesid``/``episodeid``/``radarrid``,
``language``, ``forced`` and ``hi`` as request values). Subtitle paths in the answers are paths
as Bazarr sees them: they go through ``media_management.path_mappings`` and must resolve inside
the library roots, like every inbound path (01-architecture.md section 8).
"""

import asyncio
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from pydantic import Field, SecretStr, ValidationError

from parlarr.core.errors import NotFound
from parlarr.core.health import CheckResult
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathMapping, PathNotAllowedError, map_to_local, resolve_within
from parlarr.core.redact import redact
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.session import session_scope
from parlarr.integrations.mediaservers import IntegrationError, ServiceClient, ServiceUrl
from parlarr.settings.service import get_service

if TYPE_CHECKING:
    from parlarr.integrations.connections import ConnectionRow

log = logging.getLogger(__name__)

# Bazarr's subtitle PATCH actions only queue a background job and answer 204 at once, so after a
# search the lookup lists the item again every SEARCH_POLL_SECONDS until the subtitle appears or
# SEARCH_WAIT_SECONDS have passed (a provider search usually finishes well within that).
SEARCH_WAIT_SECONDS = 120.0
SEARCH_POLL_SECONDS = 5.0


class BazarrConfig(CamelModel):
    base_url: ServiceUrl = Field(description="Address of Bazarr, e.g. http://bazarr:6767")
    api_key: SecretStr | None = Field(None, description="Settings → General → API Key")
    search_on_missing: bool = Field(
        True,
        description="Ask Bazarr to search when it has no subtitle in the language to learn.",
    )
    allow_link_local: bool = Field(
        False, description="Allow link-local and cloud metadata addresses (normally refused)."
    )


class BazarrSubtitle(CamelModel):
    path: str | None = None
    language: str
    forced: bool = False
    hi: bool = False


class _Item(CamelModel):
    """One element of ``data`` in an episodes or movies answer (other fields ignored)."""

    subtitles: list[dict[str, Any]] = Field(default_factory=list)


class BazarrClient(ServiceClient):
    service = "Bazarr"

    def __init__(self, config: BazarrConfig) -> None:
        self.config = config
        key = config.api_key.get_secret_value() if config.api_key else ""
        super().__init__(
            config.base_url,
            allow_link_local=config.allow_link_local,
            headers={"X-API-KEY": key} if key else None,
            secrets=[key],
        )

    async def check(self) -> CheckResult:
        """GET /api/system/status → "Bazarr 1.x"."""
        try:
            data = await self._json("GET", "/api/system/status")
        except IntegrationError as exc:
            return CheckResult(ok=False, message=exc.message)
        status = data.get("data") if isinstance(data, dict) else None
        version = status.get("bazarr_version") if isinstance(status, dict) else None
        if not version:
            return CheckResult(ok=False, message="this is not a Bazarr server")
        version = str(version)[:40]
        return CheckResult(ok=True, message=f"Bazarr {version}", details={"version": version})

    async def _subtitles(self, path: str, params: dict[str, Any]) -> list[BazarrSubtitle] | None:
        """The subtitles of the first item; None when Bazarr does not know the item."""
        data = await self._json("GET", path, params=params)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise IntegrationError(f"Bazarr sent an unexpected answer to {path}")
        if not items:
            return None
        try:
            item = _Item.model_validate(items[0])
        except ValidationError:
            raise IntegrationError(f"Bazarr sent an unexpected answer to {path}") from None
        found = []
        for sub in item.subtitles:
            language = get_language(str(sub.get("code2") or sub.get("code3") or ""))
            if language is None:
                continue
            path_value = sub.get("path")
            found.append(
                BazarrSubtitle(
                    path=str(path_value) if path_value else None,
                    language=language.code,
                    forced=bool(sub.get("forced")),
                    hi=bool(sub.get("hi")),
                )
            )
        return found

    async def episode_subtitles(self, sonarr_episode_id: int) -> list[BazarrSubtitle] | None:
        return await self._subtitles("/api/episodes", {"episodeid[]": sonarr_episode_id})

    async def movie_subtitles(self, radarr_movie_id: int) -> list[BazarrSubtitle] | None:
        return await self._subtitles("/api/movies", {"radarrid[]": radarr_movie_id})

    async def search_episode(
        self,
        sonarr_series_id: int,
        sonarr_episode_id: int,
        language: str,
        *,
        forced: bool = False,
        hi: bool = False,
    ) -> None:
        params = {
            "seriesid": sonarr_series_id,
            "episodeid": sonarr_episode_id,
            "language": language,
            "forced": str(forced),
            "hi": str(hi),
        }
        await self._request("PATCH", "/api/episodes/subtitles", params=params)

    async def search_movie(
        self, radarr_movie_id: int, language: str, *, forced: bool = False, hi: bool = False
    ) -> None:
        params = {
            "radarrid": radarr_movie_id,
            "language": language,
            "forced": str(forced),
            "hi": str(hi),
        }
        await self._request("PATCH", "/api/movies/subtitles", params=params)


# --- lookup used by the select stage ---


async def _arr_ids(video_path: str) -> tuple[str, int, int | None] | None:
    """("episode", episode arr id, series arr id) or ("movie", movie arr id, None)."""
    async with session_scope() as session:
        media_file = await session.scalar(sa.select(MediaFile).where(MediaFile.path == video_path))
        if media_file is None:
            return None
        if media_file.kind == "movie":
            arr_id = await session.scalar(
                sa.select(Movie.arr_id).where(Movie.id == media_file.movie_id)
            )
            return ("movie", arr_id, None) if arr_id is not None else None
        found = (
            await session.execute(
                sa.select(Episode.arr_id, Series.arr_id)
                .join(Series, Series.id == Episode.series_id)
                .where(Episode.media_file_id == media_file.id)
                .order_by(Episode.season_number, Episode.episode_number)
                .limit(1)
            )
        ).first()
    return ("episode", found[0], found[1]) if found is not None else None


async def _media_paths() -> tuple[list[str], list[PathMapping]]:
    try:
        section = await get_service().get_by_name("media_management")
    except NotFound:
        return [], []
    return list(getattr(section, "library_roots", [])), list(getattr(section, "path_mappings", []))


def _local(paths: list[str], roots: list[str], mappings: list[PathMapping]) -> list[str]:
    """Bazarr paths that map into the library roots and exist (blocking: run in a thread)."""
    found = []
    for path in paths:
        try:
            local = resolve_within(map_to_local(path, mappings), roots)
        except PathNotAllowedError:
            log.warning("Bazarr subtitle %s is outside the library roots", PurePath(path).name)
            continue
        if local.is_file():
            found.append(str(local))
    return found


async def _bazarr_rows() -> list[ConnectionRow]:
    # Imported here: ``connections`` registers this module's client, so importing it at module
    # level would be circular.
    from parlarr.integrations.connections import store

    return await store.list(kind="bazarr", enabled_only=True)


class BazarrLookupImpl:
    """Local paths of Bazarr's subtitles for a video in one language (forced subtitles
    excluded, non-SDH first). Asks every enabled Bazarr connection that knows the file; with
    ``search`` and the connection's ``search_on_missing``, a missing language triggers a
    Bazarr search, after which the item is listed again (``SEARCH_POLL_SECONDS`` apart, up to
    ``SEARCH_WAIT_SECONDS``, calling ``checkpoint`` before each poll) until the subtitle Bazarr
    wrote next to the video is rediscovered."""

    async def configured(self) -> bool:
        return bool(await _bazarr_rows())

    async def subtitles_for(
        self,
        video_path: str,
        language: str,
        *,
        search: bool,
        checkpoint: Callable[[], Awaitable[None]] | None = None,
    ) -> list[str]:
        ids = await _arr_ids(video_path)
        if ids is None:
            return []
        kind, arr_id, series_id = ids
        roots, mappings = await _media_paths()
        for row in await _bazarr_rows():
            if not isinstance(row.config, BazarrConfig):
                continue
            client = BazarrClient(row.config)
            try:
                paths = await self._ask(
                    client, kind, arr_id, series_id, language, search, checkpoint
                )
            except IntegrationError as exc:
                log.warning("Bazarr connection %s: %s", row.name, redact(exc.message))
                continue
            finally:
                await client.aclose()
            if paths is None:  # this Bazarr does not know the file
                continue
            return await asyncio.to_thread(_local, paths, roots, mappings)
        return []

    async def _ask(
        self,
        client: BazarrClient,
        kind: str,
        arr_id: int,
        series_id: int | None,
        language: str,
        search: bool,
        checkpoint: Callable[[], Awaitable[None]] | None,
    ) -> list[str] | None:
        async def listed(client: BazarrClient) -> list[str] | None:
            if kind == "movie":
                subs = await client.movie_subtitles(arr_id)
            else:
                subs = await client.episode_subtitles(arr_id)
            if subs is None:
                return None
            wanted = [s for s in subs if s.language == language and not s.forced and s.path]
            return [s.path for s in sorted(wanted, key=lambda s: s.hi) if s.path]

        paths = await listed(client)
        if paths is None or paths or not (search and client.config.search_on_missing):
            return paths
        if kind == "movie":
            await client.search_movie(arr_id, language)
        elif series_id is not None:
            await client.search_episode(series_id, arr_id, language)
        else:
            return paths
        deadline = time.monotonic() + SEARCH_WAIT_SECONDS
        while True:
            await asyncio.sleep(SEARCH_POLL_SECONDS)
            if checkpoint is not None:
                await checkpoint()
            # Each poll opens a new connection. A connection left idle for the whole sleep
            # could be closed by the server's keep-alive timeout (uvicorn's is 5 s, the poll
            # interval) just as the poll reused it. That poll then failed with a ReadError,
            # which ended the wait without the subtitle Bazarr had found (#198).
            poll = BazarrClient(client.config)
            try:
                paths = await listed(poll)
            finally:
                await poll.aclose()
            if paths is None or paths or time.monotonic() >= deadline:
                return paths


def copy_into(path: str, work_dir: Path) -> Path:
    """Copy a Bazarr subtitle into the job's ``tracks/`` folder atomically (temp file in the
    same folder, then ``os.replace``; blocking)."""
    target = work_dir / f"bazarr{Path(path).suffix.lower() or '.srt'}"
    fd, tmp = tempfile.mkstemp(dir=work_dir, prefix=f".{target.name}.", suffix=".parlarr-tmp")
    os.close(fd)
    try:
        shutil.copyfile(path, tmp)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target

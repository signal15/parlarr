"""Per-title overrides (language, layout, source priority).

``lookup`` is the ``TitleOverrides`` lookup that ``library/jobs.py`` registers with
``pipeline.select.set_title_override_lookup`` at start-up, so ``resolve_language``,
``effective_priority`` and the render stage honour a title's overrides, its owning connection's
``source_priority_override`` and its original language (01-architecture.md section 4.4).
``apply`` writes the fields present in a ``TitleOverridesUpdate`` onto a title row
(02-contracts.md section 13.2: an explicit null clears the override).
"""

from collections.abc import Collection, Mapping
from typing import Any, cast

import sqlalchemy as sa
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.db.models.library import Connection, Episode, MediaFile, Movie, Series
from parlarr.library.targets import display_title
from parlarr.pipeline.select import TitleOverrides
from parlarr.settings.sections.output_style import LayoutMode
from parlarr.settings.sections.sources import SourcePriorityItem

_PRIORITY = TypeAdapter(list[SourcePriorityItem])


def _priority(value: Any) -> list[SourcePriorityItem] | None:
    """A stored priority list; empty or unreadable (hand-edited JSON) counts as no override."""
    if not value:
        return None
    try:
        return _PRIORITY.validate_python(value)
    except ValidationError:
        return None


def _layout(value: str | None) -> LayoutMode | None:
    return cast(LayoutMode, value) if value in ("inline", "column", "both") else None


async def lookup(video_path: str, session: AsyncSession) -> TitleOverrides:
    """The overrides of the movie or series that owns ``video_path`` (none for files outside
    the synced library)."""
    return (await lookup_many([video_path], session)).get(video_path, TitleOverrides())


async def lookup_many(
    video_paths: Collection[str], session: AsyncSession
) -> dict[str, TitleOverrides]:
    """``lookup`` for many paths in one query (callers chunk long lists); a file outside the
    synced library has no entry."""
    found: dict[str, TitleOverrides] = {}
    for path, movie, series, config, season, episode in await session.execute(
        sa.select(
            MediaFile.path,
            Movie,
            Series,
            Connection.config,
            Episode.season_number,
            Episode.episode_number,
        )
        .outerjoin(Movie, Movie.id == MediaFile.movie_id)
        .outerjoin(Series, Series.id == MediaFile.series_id)
        .outerjoin(Connection, Connection.id == MediaFile.connection_id)
        .outerjoin(Episode, Episode.media_file_id == MediaFile.id)
        .where(MediaFile.path.in_(video_paths))
        .order_by(Episode.season_number, Episode.episode_number)
    ):
        if path in found:  # a multi-episode file: its first episode names it
            continue
        title: Movie | Series | None = movie or series
        connection_priority = _priority((config or {}).get("source_priority_override"))
        if title is None:
            found[path] = TitleOverrides(connection_priority=connection_priority)
            continue
        found[path] = TitleOverrides(
            language_override=title.language_override,
            original_language=title.original_language,
            layout_override=_layout(title.layout_override),
            title_priority=_priority(title.source_priority_override),
            connection_priority=connection_priority,
            title=prompt_title(title, season, episode),
        )
    return found


def prompt_title(title: Movie | Series, season: int | None, episode: int | None) -> str:
    """$title of the prompts (issue #9): the film with its year, the series with season and
    episode (no episode title), the series alone while its episode is not synced."""
    if isinstance(title, Movie):
        return display_title("movie", title.title, title.year)
    if season is None:
        return title.title
    return display_title("episode", title.title, None, season, episode)


def apply(row: Movie | Series, values: Mapping[str, Any]) -> bool:
    """Writes ``values`` (override columns) onto ``row``; True when something changed."""
    changed = False
    for name, value in values.items():
        if getattr(row, name) != value:
            setattr(row, name, value)
            changed = True
    return changed

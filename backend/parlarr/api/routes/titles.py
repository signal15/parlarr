"""Title overrides: ``PUT /movies/{id}``, ``PUT /series/{id}`` and the bulk editors
``PUT /movies/editor`` and ``PUT /series/editor`` (02-contracts.md section 13.1, owner PR-16).
Only the fields present in the body change; an explicit null clears an override."""

from collections.abc import Sequence
from typing import Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import Field, field_validator

from parlarr.api.models import ERROR_RESPONSES, DbId, PathId
from parlarr.api.routes.library import (
    MovieResource,
    SeriesResource,
    _flags,
    _movie,
    _movie_files,
    _series,
    _series_counts,
)
from parlarr.core import events
from parlarr.core.errors import NotFound
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.db.models.library import Movie, Series
from parlarr.db.session import session_scope
from parlarr.library import overrides
from parlarr.library.flags import title_states
from parlarr.settings.sections.output_style import LayoutMode
from parlarr.settings.sections.sources import SourceKind, SourcePriorityItem

router = APIRouter(tags=["titles"], responses=ERROR_RESPONSES)

_FIELDS = {"language_override", "layout_override", "source_priority_override"}


class TitleOverridesUpdate(CamelModel):
    language_override: str | None = Field(None, max_length=64)
    layout_override: LayoutMode | None = None
    source_priority_override: list[SourcePriorityItem] | None = Field(
        None, max_length=len(SourceKind)
    )

    @field_validator("language_override")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        if value is None:
            return None
        language = get_language(value)
        if language is None:
            raise ValueError(f"unknown language {value!r}")
        return language.code

    @field_validator("source_priority_override")
    @classmethod
    def _priority(cls, value: list[SourcePriorityItem] | None) -> list[SourcePriorityItem] | None:
        """A subset order is allowed (unlisted kinds are not used), but each kind at most once and
        at least one enabled, so the title is never left with no usable source. An empty list
        clears the override."""
        if not value:
            return value
        kinds = [item.kind for item in value]
        if len(set(kinds)) != len(kinds):
            raise ValueError("each source kind may appear only once")
        if not any(item.enabled for item in value):
            raise ValueError("at least one source kind must be enabled")
        return value

    def changes(self) -> dict[str, Any]:
        """Column values of the fields present in the body. An empty priority list clears the
        override too (the connection's or the global order applies)."""
        data = self.model_dump(mode="json", by_alias=False, include=self.model_fields_set & _FIELDS)
        if data.get("source_priority_override") == []:
            data["source_priority_override"] = None
        return data


class TitleEditorRequest(TitleOverridesUpdate):
    ids: list[DbId] = Field(min_length=1, max_length=1000)


async def _update(
    model: type[Movie] | type[Series], ids: Sequence[int], changes: dict[str, Any]
) -> list[Any]:
    """Applies ``changes`` to every title in ``ids`` in one transaction, sorted by sort title.
    An unknown id is a 404 that names it, and nothing changes."""
    kind: Literal["movie", "series"] = "movie" if model is Movie else "series"
    async with session_scope() as session:
        rows: list[Any] = list(await session.scalars(sa.select(model).where(model.id.in_(ids))))
        missing = sorted(set(ids) - {row.id for row in rows})
        if missing:
            raise NotFound(f"{kind} not found: {', '.join(map(str, missing))}")
        changed = [row.id for row in rows if overrides.apply(row, changes)]
    for id in changed:
        item = events.ItemChanged(
            kind=kind, id=id, change="updated", video_path=None, previous_path=None
        )
        events.bus.publish(events.EventType.LIBRARY_ITEM_CHANGED, item)
    return sorted(rows, key=lambda row: (row.sort_title, row.id))


async def _movies(rows: Sequence[Movie]) -> list[MovieResource]:
    files = await _movie_files([row.id for row in rows])
    async with session_scope() as session:
        states = await title_states([("movie", row.id) for row in rows], session)
    return [_movie(row, files.get(row.id), _flags(states, "movie", row.id)) for row in rows]


async def _series_list(rows: Sequence[Series]) -> list[SeriesResource]:
    counts = await _series_counts([row.id for row in rows])
    async with session_scope() as session:
        states = await title_states([("series", row.id) for row in rows], session)
    return [
        _series(row, counts.get(row.id, (0, 0)), _flags(states, "series", row.id)) for row in rows
    ]


@router.put("/movies/editor", response_model=list[MovieResource])
async def edit_movies(body: TitleEditorRequest) -> list[MovieResource]:
    """Bulk overrides: the same partial update for every listed movie."""
    return await _movies(await _update(Movie, body.ids, body.changes()))


@router.put("/movies/{id:int}", response_model=MovieResource)
async def update_movie(id: PathId, body: TitleOverridesUpdate) -> MovieResource:
    return (await _movies(await _update(Movie, [id], body.changes())))[0]


@router.put("/series/editor", response_model=list[SeriesResource])
async def edit_series(body: TitleEditorRequest) -> list[SeriesResource]:
    """Bulk overrides: the same partial update for every listed series."""
    return await _series_list(await _update(Series, body.ids, body.changes()))


@router.put("/series/{id:int}", response_model=SeriesResource)
async def update_series(id: PathId, body: TitleOverridesUpdate) -> SeriesResource:
    return (await _series_list(await _update(Series, [id], body.changes())))[0]

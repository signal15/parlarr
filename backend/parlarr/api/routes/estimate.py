"""Cost and time estimates before generating (02-contracts.md section 13.1, owner PR-17; spec
section 1 lesson 10). Used by the generate dialogs, the title detail Cost card and the
Recommendations bulk confirmation."""

from pathlib import Path

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import Field, field_validator

from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.routes.generate import PathStr, confine
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel, Id
from parlarr.db.models.library import MediaFile
from parlarr.db.session import session_scope
from parlarr.library.estimates import ItemEstimate, estimate_items, total
from parlarr.library.flags import TitleKind, chunks, title_states
from parlarr.library.recommend import OPEN
from parlarr.library.targets import LibraryGenerateRequest, resolve_targets
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.service import get_service

router = APIRouter(tags=["estimate"], responses=ERROR_RESPONSES)


class EstimateRequest(CamelModel):
    video_paths: list[PathStr] = Field(default_factory=list, max_length=500)
    movie_ids: list[Id] = Field(default_factory=list, max_length=1000)
    series_ids: list[Id] = Field(default_factory=list, max_length=1000)
    episode_ids: list[Id] = Field(default_factory=list, max_length=1000)
    language: str | None = None  # None = each title's language
    # Only the title files a Generate with onlyMissing would enqueue: generation none,
    # out_of_date or failed, and not blocklisted when they come from a series.
    only_missing: bool = False

    @field_validator("language")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        if value is None:
            return None
        language = get_language(value)
        if language is None:
            raise ValueError(f"unknown language {value!r}")
        return language.code


class EstimateItem(CamelModel):
    video_path: str
    title: str
    estimate: ItemEstimate


class EstimateResponse(CamelModel):
    items: list[EstimateItem]
    total_cost_usd: float | None  # None when any item's price is unknown
    total_seconds: int


@router.post("/estimate", response_model=EstimateResponse)
async def estimate(body: EstimateRequest) -> EstimateResponse:
    """One estimate per media file of the chosen titles and per given path (paths must lie
    inside a library root). Nothing is probed: a file without a stored probe is planned from the
    sidecar subtitles a listing of its folder finds, and its cue count comes from its runtime."""
    paths = [str(confine(path)) for path in body.video_paths]
    learning = get_service().get_cached(LanguagesSettings).learning_languages
    fallback = learning[0].code if learning else None
    async with session_scope() as session:
        titles: dict[str, str] = {}
        if body.movie_ids or body.series_ids or body.episode_ids:
            request = LibraryGenerateRequest(
                movie_ids=body.movie_ids, series_ids=body.series_ids, episode_ids=body.episode_ids
            )
            titles = {t.video_path: t.title for t in await resolve_targets(request, session)}
        for path in paths:
            titles.setdefault(path, Path(path).stem)
        owners: dict[str, tuple[TitleKind, int]] = {}
        for part in chunks(list(titles)):
            for media in await session.scalars(
                sa.select(MediaFile).where(MediaFile.path.in_(part))
            ):
                owners[media.path] = (
                    ("movie", media.movie_id)
                    if media.movie_id
                    else ("series", media.series_id or 0)
                )
        states = await title_states(list(set(owners.values())), session, body.language)
        if body.only_missing:
            files = {f.file.path: f for s in states.values() for f in s.files}
            series = set(body.series_ids)
            for path in [p for p in titles if p in files and p not in paths]:
                file = files[path]
                from_series = file.file.series_id in series
                if file.generation not in OPEN or (file.blocklisted and from_series):
                    del titles[path]
        languages = []
        for path in titles:
            state = states.get(owners[path]) if path in owners else None
            languages.append(body.language or (state.language if state else None) or fallback)
        estimates = await estimate_items(list(zip(titles, languages, strict=True)), session)
    summed = total(estimates)
    return EstimateResponse(
        items=[
            EstimateItem(video_path=path, title=title, estimate=item)
            for (path, title), item in zip(titles.items(), estimates, strict=True)
        ],
        total_cost_usd=summed.cost_usd,
        total_seconds=summed.duration_seconds,
    )

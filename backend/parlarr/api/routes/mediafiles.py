"""``GET /api/v1/mediafiles/{id}``: one library file with its tracks, gate verdicts, source plan,
outputs, cue sets, jobs and cost, for title detail (02-contracts.md section 13.1, owner PR-16)."""

import asyncio
import os
from typing import Literal, cast

import sqlalchemy as sa
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.api.models import ERROR_RESPONSES, PathId
from parlarr.api.routes.cuesets import CueSetResource, _resources
from parlarr.api.routes.library import MediaFileSummary, _jobs_and_cost, _summary
from parlarr.api.routes.outputs import GeneratedFileResource, _resource
from parlarr.core.errors import NotFound
from parlarr.core.events import JobSummary
from parlarr.core.models import CamelModel
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.models.pipeline import CueSet, GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.library.targets import display_title
from parlarr.pipeline.models import SourcePlan
from parlarr.pipeline.outputs import current_style_hashes
from parlarr.pipeline.select import preview_plan
from parlarr.sources.models import ProbeResult, TrackVerdict

router = APIRouter(tags=["mediafiles"], responses=ERROR_RESPONSES)


class MediaFileDetail(CamelModel):
    file: MediaFileSummary
    title_kind: Literal["movie", "episode"]
    title_id: int  # movies.id / episodes.id
    display_title: str
    probe: ProbeResult | None  # None until the file was probed (or it changed since)
    verdicts: dict[str, list[TrackVerdict]]  # per evaluated language
    plan: SourcePlan | None
    outputs: list[GeneratedFileResource]
    cue_sets: list[CueSetResource]
    jobs: list[JobSummary]
    cost_usd: float


async def title_of(
    session: AsyncSession, file: MediaFile
) -> tuple[Literal["movie", "episode"], int, str] | None:
    """(kind, movie or episode id, display title) of a library file; a multi-episode file is
    named after its first episode."""
    if file.movie_id is not None:
        movie = await session.get(Movie, file.movie_id)
        if movie is None:
            return None
        return "movie", movie.id, display_title("movie", movie.title, movie.year)
    row = (
        await session.execute(
            sa.select(Episode, Series)
            .join(Series, Series.id == Episode.series_id)
            .where(Episode.media_file_id == file.id)
            .order_by(Episode.season_number, Episode.episode_number)
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    episode, series = row
    name = display_title(
        "episode",
        series.title,
        series.year,
        episode.season_number,
        episode.episode_number,
        episode.title,
    )
    return "episode", episode.id, name


async def _current_probe(path: str) -> ProbeResultRow | None:
    """The stored probe while the file's size and mtime still match it. This route never runs
    ffprobe: title detail offers Re-probe (``GET /probe?refresh=true``) instead."""
    try:
        stat = await asyncio.to_thread(os.stat, path)
    except OSError:
        return None
    async with session_scope() as session:
        row = await session.get(ProbeResultRow, path)
    if row is None or (row.size, row.mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        return None
    return row


@router.get("/mediafiles/{id:int}", response_model=MediaFileDetail)
async def get_media_file(id: PathId) -> MediaFileDetail:
    async with session_scope() as session:
        file = await session.get(MediaFile, id)
        title = await title_of(session, file) if file is not None else None
        if file is None or title is None:
            raise NotFound(f"media file {id} does not exist")
        outputs = (
            await session.execute(
                sa.select(GeneratedFile, CueSet.edited_at, CueSet.rendered_at)
                .outerjoin(CueSet, CueSet.id == GeneratedFile.cue_set_id)
                .where(GeneratedFile.video_path == file.path)
                .order_by(GeneratedFile.path)
            )
        ).all()
        sets = list(
            await session.scalars(
                sa.select(CueSet).where(CueSet.video_path == file.path).order_by(CueSet.id.desc())
            )
        )
    probe: ProbeResult | None = None
    plan: SourcePlan | None = None
    verdicts: dict[str, list[TrackVerdict]] = {}
    if (row := await _current_probe(file.path)) is not None:
        verdicts = {
            language: [TrackVerdict.model_validate(v) for v in items]
            for language, items in row.verdicts.items()
        }
        async with session_scope() as session:
            probe, current, plan = await preview_plan(file.path, None, session)
        if current:
            verdicts[current[0].language] = current
    jobs, cost = await _jobs_and_cost([file.path])
    style = await asyncio.to_thread(current_style_hashes)
    kind, title_id, name = title
    return MediaFileDetail(
        file=cast(MediaFileSummary, _summary(file)),
        title_kind=kind,
        title_id=title_id,
        display_title=name,
        probe=probe,
        verdicts=verdicts,
        plan=plan,
        outputs=[await asyncio.to_thread(_resource, *out, style) for out in outputs],
        cue_sets=await _resources(sets),
        jobs=jobs,
        cost_usd=cost,
    )

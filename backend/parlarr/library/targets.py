"""Title-based generation (D-A12): resolve movies, series, seasons, episodes and files into
generate targets and enqueue them (02-contracts.md section 12, ``POST /library/generate``)."""

from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

import sqlalchemy as sa
from pydantic import Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel, Id
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import GeneratePayload, Priority, RequestedBy
from parlarr.library.flags import FileState, GenerationStatus, file_states
from parlarr.pipeline.select import output_refusal
from parlarr.settings.sections.output_style import LayoutMode


def _ids() -> Any:
    return Field(default_factory=list, max_length=1000)


class LibraryGenerateRequest(CamelModel):
    movie_ids: list[Id] = _ids()
    series_ids: list[Id] = _ids()
    episode_ids: list[Id] = _ids()
    media_file_ids: list[Id] = _ids()
    season_number: int | None = None  # with series_ids: only this season
    only_missing: bool = True
    language: str | None = None
    layout: LayoutMode | None = None
    regenerate: bool = False
    priority: int | None = Field(None, ge=-100, le=100)

    @field_validator("language")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        if value is None:
            return None
        language = get_language(value)
        if language is None:
            raise ValueError(f"unknown language {value!r}")
        return language.code


class ResolvedTarget(CamelModel):
    video_path: str
    media_file_id: int
    title_kind: Literal["movie", "episode"]
    title_id: int
    title: str
    language: str | None
    layout: LayoutMode | None


class SkippedItem(CamelModel):
    video_path: str
    reason: str


class GenerateResponse(CamelModel):
    jobs: list[queue.JobRef]
    skipped: list[SkippedItem]


def display_title(
    kind: Literal["movie", "episode"],
    title: str,
    year: int | None,
    season: int | None = None,
    episode: int | None = None,
    episode_title: str | None = None,
) -> str:
    """ "Invented Show S01E02 · Episode Title" / "Invented Film (2021)"."""
    if kind == "movie":
        text = f"{title} ({year})" if year else title
    else:
        text = f"{title} S{season or 0:02d}E{episode or 0:02d}"
        if episode_title:
            text += f" · {episode_title}"
    return text[:512]


def _layout(value: str | None) -> LayoutMode | None:
    return cast(LayoutMode, value) if value in ("inline", "column", "both") else None


async def resolve_targets(
    request: LibraryGenerateRequest, session: AsyncSession
) -> list[ResolvedTarget]:
    """One target per media file (a multi-episode file once, named after its first episode),
    movies first, then episodes in series, season and episode order. Unknown ids are ignored.
    The target language and layout are the request's, else the title's override."""
    targets: dict[int, ResolvedTarget] = {}

    def add(
        file: MediaFile,
        kind: Literal["movie", "episode"],
        title_id: int,
        name: str,
        owner: Series | Movie,
    ) -> None:
        if file.id not in targets:
            targets[file.id] = ResolvedTarget(
                video_path=file.path,
                media_file_id=file.id,
                title_kind=kind,
                title_id=title_id,
                title=name,
                language=request.language or owner.language_override,
                layout=request.layout or _layout(owner.layout_override),
            )

    movies = sa.or_(Movie.id.in_(request.movie_ids), MediaFile.id.in_(request.media_file_ids))
    for movie, file in await session.execute(
        sa.select(Movie, MediaFile)
        .join(MediaFile, MediaFile.movie_id == Movie.id)
        .where(movies)
        .order_by(Movie.sort_title, MediaFile.id)
    ):
        add(file, "movie", movie.id, display_title("movie", movie.title, movie.year), movie)

    in_series: Any = Series.id.in_(request.series_ids)
    if request.season_number is not None:
        in_series = sa.and_(in_series, Episode.season_number == request.season_number)
    episodes = sa.or_(
        in_series, Episode.id.in_(request.episode_ids), MediaFile.id.in_(request.media_file_ids)
    )
    for series, episode, file in await session.execute(
        sa.select(Series, Episode, MediaFile)
        .join(Episode, Episode.series_id == Series.id)
        .join(MediaFile, MediaFile.id == Episode.media_file_id)
        .where(episodes)
        .order_by(Series.sort_title, Episode.season_number, Episode.episode_number)
    ):
        name = display_title(
            "episode",
            series.title,
            series.year,
            episode.season_number,
            episode.episode_number,
            episode.title,
        )
        add(file, "episode", episode.id, name, series)
    return list(targets.values())


async def enqueue_targets(
    targets: Sequence[ResolvedTarget],
    *,
    language: str | None,
    layout: LayoutMode | None,
    regenerate: bool,
    priority: int,
    requested_by: RequestedBy,
    respect_blocklist: bool,
    rerender: Mapping[int, int] | None = None,  # media file id -> cue set to re-render for free
) -> GenerateResponse:
    """One ``generate`` job per target (an active duplicate is returned with ``created=false``);
    blocklisted targets are reported in ``skipped`` when ``respect_blocklist``, and so are
    targets whose outputs the job could not write (``output_refusal``)."""
    jobs: list[queue.JobRef] = []
    skipped: list[SkippedItem] = []
    for target in targets:
        payload = GeneratePayload(
            video_path=target.video_path,
            language=language or target.language,
            layout=layout or target.layout,
            regenerate=regenerate,
            from_cue_set_id=(rerender or {}).get(target.media_file_id),
            title_kind=target.title_kind,
            title_id=target.title_id,
        )
        if (refusal := await output_refusal(payload)) is not None:
            skipped.append(SkippedItem(video_path=target.video_path, reason=refusal))
            continue
        ref = await queue.enqueue_generate(
            payload,
            title=target.title,
            requested_by=requested_by,
            priority=priority,
            respect_blocklist=respect_blocklist,
        )
        if ref is None:
            skipped.append(SkippedItem(video_path=target.video_path, reason="blocklisted"))
        else:
            jobs.append(ref)
    return GenerateResponse(jobs=jobs, skipped=skipped)


async def generate(request: LibraryGenerateRequest) -> GenerateResponse:
    """``POST /library/generate``. Files chosen one by one (movies, episodes, media files) are
    manual requests and run even when blocklisted (05-review-checklists CQ-51); the episode files
    a series or season expands to skip blocklisted files and report them in ``skipped``. With
    ``only_missing`` (and no ``regenerate``) files whose generation status (``flags``) is
    ``generated`` are skipped, ``out_of_date`` files are enqueued with ``regenerate`` so the
    pipeline may replace its own stale output (as a free re-render of their cue set when only
    the cues or the style changed, 01-architecture.md section 5 step 7), and queued or running
    files come back as their active job (``created=false``)."""
    direct_only = request.model_copy(update={"series_ids": []})
    series_only = request.model_copy(
        update={"movie_ids": [], "episode_ids": [], "media_file_ids": []}
    )
    async with session_scope() as session:
        direct = await resolve_targets(direct_only, session)
        chosen = {t.media_file_id for t in direct}
        expanded = [
            t for t in await resolve_targets(series_only, session) if t.media_file_id not in chosen
        ]
        states: dict[int, FileState] = {}
        if request.only_missing and not request.regenerate:
            ids = [t.media_file_id for t in (*direct, *expanded)]
            states = await file_states(ids, session, request.language)
    done = {i for i, s in states.items() if s.generation is GenerationStatus.GENERATED}
    stale = {i for i, s in states.items() if s.generation is GenerationStatus.OUT_OF_DATE}
    rerender = {
        i: s.rerender_cue_set_id
        for i, s in states.items()
        if i in stale and s.rerender_cue_set_id is not None
    }
    skipped = [
        SkippedItem(video_path=t.video_path, reason="already generated")
        for t in (*direct, *expanded)
        if t.media_file_id in done
    ]
    direct = [t for t in direct if t.media_file_id not in done]
    expanded = [t for t in expanded if t.media_file_id not in done]
    if request.priority is not None:
        priority = request.priority
    else:  # a single item from the UI runs first, bulk requests at normal priority
        priority = Priority.HIGH if len(direct) + len(expanded) == 1 else Priority.NORMAL
    responses = [
        await enqueue_targets(
            [t for t in group if (t.media_file_id in stale) == redo],
            language=request.language,
            layout=request.layout,
            regenerate=request.regenerate or redo,
            priority=priority,
            requested_by=RequestedBy.UI,
            respect_blocklist=respect,
            rerender=rerender,
        )
        for group, respect in ((direct, False), (expanded, True))
        for redo in (False, True)
    ]
    return GenerateResponse(
        jobs=[ref for r in responses for ref in r.jobs],
        skipped=[*skipped, *(item for r in responses for item in r.skipped)],
    )

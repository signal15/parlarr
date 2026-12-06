"""Library: movies, series, search, sync and title-based generation (02-contracts.md section
13.1, owner PR-12; flag filters and ``flags``/``generation`` values come with PR-17)."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal, cast

import sqlalchemy as sa
from fastapi import APIRouter, Query

from parlarr.api.models import ERROR_RESPONSES, Page
from parlarr.api.routes.activity import Paging, PagingDep, paged
from parlarr.core.errors import NotFound, ValidationFailed
from parlarr.core.events import JobSummary
from parlarr.core.languages import get_language
from parlarr.core.models import MAX_ID, CamelModel
from parlarr.db.models.jobs import Job
from parlarr.db.models.library import Episode, MediaFile, Movie, Season, Series
from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.jobs import queue
from parlarr.jobs.payloads import JobType, LibrarySyncPayload, Priority, RequestedBy
from parlarr.library import targets
from parlarr.library.flags import (
    GenerationStatus,
    TextTrackStatus,
    TitleFlags,
    TitleKind,
    TitleState,
    title_states,
)
from parlarr.library.sync import ARR_KINDS
from parlarr.library.targets import GenerateResponse, LibraryGenerateRequest
from parlarr.settings.sections.sources import SourcePriorityItem

router = APIRouter(tags=["library"], responses=ERROR_RESPONSES)


class MediaFileSummary(CamelModel):
    id: int
    path: str
    size: int
    quality: str | None
    audio_languages: list[str]
    subtitle_languages: list[str]
    runtime_ms: int | None


class EpisodeResource(CamelModel):
    id: int
    season_number: int
    episode_number: int
    title: str | None
    air_date_utc: datetime | None
    monitored: bool
    file: MediaFileSummary | None
    generation: GenerationStatus | None = None  # filled from PR-17 on (D-A15)
    text_track: TextTrackStatus | None = None  # of the episode's file (forced-only shows, #134)


class SeasonResource(CamelModel):
    season_number: int
    monitored: bool
    episode_count: int
    file_count: int
    generated_count: int


class TitleBase(CamelModel):
    id: int
    connection_id: int
    arr_id: int
    title: str
    sort_title: str
    year: int | None
    original_language: str | None
    effective_language: str | None
    monitored: bool
    status: str | None
    genres: list[str]
    rating: float | None
    votes: int | None
    tags: list[str]
    quality_profile: str | None
    overview: str | None
    poster_url: str | None  # Parlarr's cover proxy path under /api/v1, for ?apikey= use
    fanart_url: str | None
    path: str
    language_override: str | None
    layout_override: str | None
    source_priority_override: list[SourcePriorityItem] | None
    flags: TitleFlags | None = None  # filled from PR-17 on (D-A15)


class MovieResource(TitleBase):
    studio: str | None
    popularity: float | None
    has_file: bool
    file: MediaFileSummary | None


class SeriesResource(TitleBase):
    network: str | None
    season_count: int
    episode_file_count: int


class MovieDetail(MovieResource):
    jobs: list[JobSummary]
    cost_usd: float


class SeriesDetail(SeriesResource):
    seasons: list[SeasonResource]
    episodes: list[EpisodeResource]
    cost_usd: float


class SearchResult(CamelModel):
    kind: Literal["movie", "series"]
    id: int
    title: str
    year: int | None
    poster_url: str | None


class SyncRequest(CamelModel):
    connection_id: int | None = None
    full: bool = False


# --- helpers ---


def _summary(file: MediaFile | None) -> MediaFileSummary | None:
    if file is None:
        return None
    return MediaFileSummary(
        id=file.id,
        path=file.path,
        size=file.size,
        quality=file.quality,
        audio_languages=file.audio_languages,
        subtitle_languages=file.subtitle_languages,
        runtime_ms=file.runtime_ms,
    )


def _cover(kind: str, row: Movie | Series, url: str | None, cover: str) -> str | None:
    return f"/mediacover/{kind}/{row.id}/{cover}" if url else None


def _title_fields(kind: str, row: Movie | Series) -> dict[str, Any]:
    return {
        "id": row.id,
        "connection_id": row.connection_id,
        "arr_id": row.arr_id,
        "title": row.title,
        "sort_title": row.sort_title,
        "year": row.year,
        "original_language": row.original_language,
        "effective_language": row.language_override or row.original_language,
        "monitored": row.monitored,
        "status": row.status,
        "genres": row.genres,
        "rating": row.rating,
        "votes": row.votes,
        "tags": row.tags,
        "quality_profile": row.quality_profile,
        "overview": row.overview,
        "poster_url": _cover(kind, row, row.poster_url, "poster"),
        "fanart_url": _cover(kind, row, row.fanart_url, "fanart"),
        "path": row.path,
        "language_override": row.language_override,
        "layout_override": row.layout_override,
        "source_priority_override": row.source_priority_override,
    }


def _filters(
    model: type[Movie] | type[Series],
    search: str | None,
    connection_id: int | None,
    language: str | None,
    monitored: bool | None,
) -> list[sa.ColumnElement[bool]]:
    where: list[sa.ColumnElement[bool]] = []
    if search:
        where.append(sa.func.lower(model.title).contains(search.lower(), autoescape=True))
    if connection_id is not None:
        where.append(model.connection_id == connection_id)
    if language:
        found = get_language(language)
        if found is None:
            raise ValidationFailed(
                f"unknown language {language!r}",
                details=[
                    {"loc": ["query", "language"], "msg": "unknown language", "type": "value"}
                ],
            )
        where.append(
            sa.func.coalesce(model.language_override, model.original_language) == found.code
        )
    if monitored is not None:
        where.append(model.monitored.is_(monitored))
    return where


async def _movie_files(movie_ids: Sequence[int]) -> dict[int, MediaFile]:
    async with session_scope() as session:
        files = await session.scalars(
            sa.select(MediaFile).where(MediaFile.movie_id.in_(movie_ids)).order_by(MediaFile.id)
        )
        found: dict[int, MediaFile] = {}
        for file in files:
            found.setdefault(file.movie_id or 0, file)
        return found


def _movie(row: Movie, file: MediaFile | None, flags: TitleFlags | None) -> MovieResource:
    return MovieResource(
        **_title_fields("movie", row),
        flags=flags,
        studio=row.studio,
        popularity=row.popularity,
        has_file=row.has_file,
        file=_summary(file),
    )


_FILE_COUNT = (
    sa.select(sa.func.count(MediaFile.id))
    .where(MediaFile.series_id == Series.id)
    .correlate(Series)
    .scalar_subquery()
)
_SEASON_COUNT = (
    sa.select(sa.func.count(Season.id))
    .where(Season.series_id == Series.id, Season.season_number > 0)
    .correlate(Series)
    .scalar_subquery()
)


async def _series_counts(series_ids: Sequence[int]) -> dict[int, tuple[int, int]]:
    async with session_scope() as session:
        rows = await session.execute(
            sa.select(Series.id, _SEASON_COUNT, _FILE_COUNT).where(Series.id.in_(series_ids))
        )
        return {series_id: (seasons, files) for series_id, seasons, files in rows}


def _series(row: Series, counts: tuple[int, int], flags: TitleFlags | None) -> SeriesResource:
    return SeriesResource(
        **_title_fields("series", row),
        flags=flags,
        network=row.network,
        season_count=counts[0],
        episode_file_count=counts[1],
    )


async def _jobs_and_cost(paths: Sequence[str]) -> tuple[list[JobSummary], float]:
    """Jobs for these files (newest first, at most 100) and their total cost."""
    if not paths:
        return [], 0.0
    async with session_scope() as session:
        jobs = await session.scalars(
            sa.select(Job).where(Job.video_path.in_(paths)).order_by(Job.id.desc()).limit(100)
        )
        summaries = [queue.summary(job) for job in jobs]
        total = await session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(Job.cost_microusd), 0)).where(
                Job.video_path.in_(paths)
            )
        )
    return summaries, int(total or 0) / 1_000_000


def _last_generated(column: Any, model: type[Movie] | type[Series]) -> Any:
    """Newest output of a title's files, for the ``lastGeneratedAt`` sort."""
    return (
        sa.select(sa.func.max(GeneratedFile.updated_at))
        .join(MediaFile, MediaFile.path == GeneratedFile.video_path)
        .where(column == model.id)
        .correlate(model)
        .scalar_subquery()
    )


FlagFilter = Annotated[Literal["foreign", "learning"] | None, Query()]
TextTrackFilter = Annotated[TextTrackStatus | None, Query(alias="textTrack")]
GenerationFilter = Annotated[GenerationStatus | None, Query()]
type FlagFilters = tuple[str | None, TextTrackStatus | None, GenerationStatus | None]
type States = dict[tuple[str, int], TitleState]


def _flag_match(flags: TitleFlags, filters: FlagFilters) -> bool:
    flag, text_track, generation = filters
    if flag == "foreign" and not flags.foreign:
        return False
    if flag == "learning" and flags.learning_language is None:
        return False
    if text_track is not None and flags.text_track is not text_track:
        return False
    return generation is None or flags.generation is generation


async def _page_with_flags[T: (Movie, Series)](
    kind: TitleKind,
    query: sa.Select[T],
    paging: Paging,
    sort_keys: dict[str, Any],
    default_order: list[Any],
    tiebreak: Any,
    filters: FlagFilters,
) -> tuple[int, list[T], States]:
    """One page of titles with their flags. Flag filters are evaluated in Python over every
    title the SQL filters match.

    ponytail: fine for libraries of a few thousand titles (one set of bulk queries plus a
    ``stat`` per output); store flags in a table if flag-filtered lists get slow.
    """
    if not any(filters):
        total, rows = await paged(query, paging, sort_keys, default_order, tiebreak)
        async with session_scope() as session:
            states = await title_states([(kind, row.id) for row in rows], session)
        return total, rows, states
    everything = paging.model_copy(update={"page": 1, "page_size": 10**9})
    _, rows = await paged(query, everything, sort_keys, default_order, tiebreak)
    async with session_scope() as session:
        states = await title_states([(kind, row.id) for row in rows], session)
    kept = [
        row
        for row in rows
        if (state := states.get((kind, row.id))) and _flag_match(state.flags, filters)
    ]
    start = (paging.page - 1) * paging.page_size
    return len(kept), kept[start : start + paging.page_size], states


def _flags(states: States, kind: str, id: int) -> TitleFlags | None:
    state = states.get((kind, id))
    return state.flags if state else None


# --- routes ---

MOVIE_SORT_KEYS: dict[str, Any] = {
    "sortTitle": Movie.sort_title,
    "year": Movie.year,
    "originalLanguage": Movie.original_language,
    "rating": Movie.rating,
    "popularity": Movie.popularity,
    "lastGeneratedAt": _last_generated(MediaFile.movie_id, Movie),
}
SERIES_SORT_KEYS: dict[str, Any] = {
    "sortTitle": Series.sort_title,
    "year": Series.year,
    "originalLanguage": Series.original_language,
    "rating": Series.rating,
    "episodeFileCount": _FILE_COUNT,
    "lastGeneratedAt": _last_generated(MediaFile.series_id, Series),
}
Search = Annotated[str | None, Query(max_length=200)]
ConnectionId = Annotated[int | None, Query(alias="connectionId", ge=1, le=MAX_ID)]
LanguageFilter = Annotated[str | None, Query(max_length=64)]


@router.get("/movies", response_model=Page[MovieResource])
async def get_movies(
    paging: PagingDep,
    search: Search = None,
    connection_id: ConnectionId = None,
    language: LanguageFilter = None,
    monitored: bool | None = None,
    flag: FlagFilter = None,
    text_track: TextTrackFilter = None,
    generation: GenerationFilter = None,
) -> Page[MovieResource]:
    query = sa.select(Movie).where(*_filters(Movie, search, connection_id, language, monitored))
    total, rows, states = await _page_with_flags(
        "movie",
        query,
        paging,
        MOVIE_SORT_KEYS,
        [Movie.sort_title.asc(), Movie.id.asc()],
        Movie.id.asc(),
        (flag, text_track, generation),
    )
    files = await _movie_files([row.id for row in rows])
    return Page[MovieResource](
        page=paging.page,
        page_size=paging.page_size,
        total_records=total,
        records=[_movie(row, files.get(row.id), _flags(states, "movie", row.id)) for row in rows],
    )


@router.get("/movies/{id:int}", response_model=MovieDetail)
async def get_movie(id: int) -> MovieDetail:
    async with session_scope() as session:
        row = await session.get(Movie, id)
    if row is None:
        raise NotFound(f"movie {id} does not exist")
    file = (await _movie_files([id])).get(id)
    jobs, cost = await _jobs_and_cost([file.path] if file else [])
    async with session_scope() as session:
        states = await title_states([("movie", id)], session)
    resource = _movie(row, file, _flags(states, "movie", id))
    return MovieDetail(**resource.model_dump(), jobs=jobs, cost_usd=cost)


@router.get("/series", response_model=Page[SeriesResource])
async def get_series_list(
    paging: PagingDep,
    search: Search = None,
    connection_id: ConnectionId = None,
    language: LanguageFilter = None,
    monitored: bool | None = None,
    flag: FlagFilter = None,
    text_track: TextTrackFilter = None,
    generation: GenerationFilter = None,
) -> Page[SeriesResource]:
    query = sa.select(Series).where(*_filters(Series, search, connection_id, language, monitored))
    total, rows, states = await _page_with_flags(
        "series",
        query,
        paging,
        SERIES_SORT_KEYS,
        [Series.sort_title.asc(), Series.id.asc()],
        Series.id.asc(),
        (flag, text_track, generation),
    )
    counts = await _series_counts([row.id for row in rows])
    return Page[SeriesResource](
        page=paging.page,
        page_size=paging.page_size,
        total_records=total,
        records=[
            _series(row, counts.get(row.id, (0, 0)), _flags(states, "series", row.id))
            for row in rows
        ],
    )


@router.get("/series/{id:int}", response_model=SeriesDetail)
async def get_series(id: int) -> SeriesDetail:
    async with session_scope() as session:
        row = await session.get(Series, id)
        if row is None:
            raise NotFound(f"series {id} does not exist")
        seasons = list(
            await session.scalars(
                sa.select(Season).where(Season.series_id == id).order_by(Season.season_number)
            )
        )
        episodes = list(
            await session.execute(
                sa.select(Episode, MediaFile)
                .outerjoin(MediaFile, MediaFile.id == Episode.media_file_id)
                .where(Episode.series_id == id)
                .order_by(Episode.season_number, Episode.episode_number)
            )
        )
        paths = sorted({file.path for _, file in episodes if file is not None})
        state = (await title_states([("series", id)], session)).get(("series", id))
    status = {f.file.id: f.generation for f in state.files} if state else {}
    tracks = {f.file.id: f.text_track for f in state.files} if state else {}
    resources = [
        EpisodeResource(
            id=episode.id,
            season_number=episode.season_number,
            episode_number=episode.episode_number,
            title=episode.title,
            air_date_utc=episode.air_date_utc,
            monitored=episode.monitored,
            file=_summary(file),
            generation=status.get(file.id) if file else None,
            text_track=tracks.get(file.id) if file else None,
        )
        for episode, file in episodes
    ]
    season_resources = []
    for season in seasons:
        files = {f.id for e, f in episodes if f and e.season_number == season.season_number}
        season_resources.append(
            SeasonResource(
                season_number=season.season_number,
                monitored=season.monitored,
                episode_count=sum(
                    1 for e, _ in episodes if e.season_number == season.season_number
                ),
                file_count=len(files),
                generated_count=sum(status.get(i) is GenerationStatus.GENERATED for i in files),
            )
        )
    counts = (sum(1 for s in seasons if s.season_number > 0), len(paths))
    _, cost = await _jobs_and_cost(paths)
    return SeriesDetail(
        **_series(row, counts, state.flags if state else None).model_dump(),
        seasons=season_resources,
        episodes=resources,
        cost_usd=cost,
    )


@router.get("/library/search", response_model=list[SearchResult])
async def search_library(
    term: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SearchResult]:
    """Movies and series whose title contains ``term`` (case-insensitive), by sort title."""
    found: list[tuple[str, SearchResult]] = []
    async with session_scope() as session:
        kinds: tuple[tuple[Literal["movie", "series"], type[Movie] | type[Series]], ...] = (
            ("movie", Movie),
            ("series", Series),
        )
        for kind, model in kinds:
            query = (
                sa.select(model)
                .where(sa.func.lower(model.title).contains(term.lower(), autoescape=True))
                .order_by(model.sort_title, model.id)
                .limit(limit)
            )
            rows = cast(Sequence[Movie | Series], (await session.scalars(query)).all())
            found += [
                (
                    row.sort_title,
                    SearchResult(
                        kind=kind,
                        id=row.id,
                        title=row.title,
                        year=row.year,
                        poster_url=_cover(kind, row, row.poster_url, "poster"),
                    ),
                )
                for row in rows
            ]
    return [result for _, result in sorted(found, key=lambda item: item[0])][:limit]


@router.post("/library/sync", response_model=queue.JobRef)
async def sync_library(body: SyncRequest) -> queue.JobRef:
    """Enqueue a library sync of one connection or of every enabled Sonarr/Radarr connection
    (incremental unless ``full``)."""
    title = "Full library sync" if body.full else "Library sync"
    if body.connection_id is not None:
        row = await store.get(body.connection_id)
        if row.kind not in ARR_KINDS:
            raise ValidationFailed(f"connection {row.id} is not a Sonarr or Radarr connection")
        if not row.enabled:
            raise ValidationFailed(f"connection {row.name!r} is disabled")
        title += f": {row.name}"
    return await queue.enqueue(
        JobType.LIBRARY_SYNC,
        LibrarySyncPayload(connection_id=body.connection_id, full=body.full),
        title=title,
        requested_by=RequestedBy.UI,
        priority=Priority.HIGH,
    )


@router.post("/library/generate", response_model=GenerateResponse)
async def generate_from_library(body: LibraryGenerateRequest) -> GenerateResponse:
    """One generate job per media file of the chosen titles (D-A12); skipped files are listed
    with the reason."""
    return await targets.generate(body)

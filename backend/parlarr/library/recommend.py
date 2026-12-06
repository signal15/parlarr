"""Recommendations: which flagged titles are worth generating, scored with the binding weights of
02-contracts.md section 12 and explained per factor (spec section 7).

``refresh`` recomputes the ``recommendations`` table (the ``recommendations_refresh`` task, every
12 h, after each library sync, after each completed generate job and after probe jobs: at once
when the last queued probe finishes, debounced while more are left) and reports the rows that are
new since the last ``recommendations.new`` event.
"""

import asyncio
import logging
import math
from collections.abc import Callable, Sequence
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.models import CamelModel
from parlarr.db.base import utcnow
from parlarr.db.models.jobs import Job
from parlarr.db.models.library import Movie, Series
from parlarr.db.models.rules import RecommendationRow
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import JobStatus, JobType, Priority, RequestedBy, TaskPayload
from parlarr.library.estimates import ItemEstimate, estimate_items, source_options, total
from parlarr.library.flags import (
    GenerationStatus,
    TextTrackStatus,
    TitleFlags,
    TitleKind,
    TitleState,
    title_states,
)
from parlarr.library.targets import display_title
from parlarr.settings.sections.budgets import BudgetsSettings
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

FactorName = Literal["language", "source_quality", "cost", "popularity", "audio_language"]
AudioTag = Literal["match", "untagged", "other"]
# Files that still need a current output (excluded: generated, queued, running).
OPEN = (GenerationStatus.NONE, GenerationStatus.OUT_OF_DATE, GenerationStatus.FAILED)
PROBE_DEBOUNCE_S = 60.0  # while a burst of probes runs, refresh at most once a minute


class ScoreFactor(CamelModel):
    name: FactorName
    points: float
    max_points: float
    explanation: str


class Recommendation(CamelModel):
    id: int
    title_kind: Literal["movie", "series"]
    title_id: int
    title: str
    year: int | None
    language: str
    score: float
    factors: list[ScoreFactor]
    estimate: ItemEstimate
    poster_url: str | None
    flags: TitleFlags


def _factor(name: FactorName, points: float, max_points: float, text: str) -> ScoreFactor:
    return ScoreFactor(name=name, points=round(points, 2), max_points=max_points, explanation=text)


def score(
    *,
    language_rank: int | None,
    audio_only: bool,
    text_track: TextTrackStatus,
    bazarr_and_whisper: bool,
    whisper: bool,
    ocr: bool,
    estimate_usd: float | None,
    job_limit_usd: float | None,
    rating: float | None,
    votes: int | None,
    audio_tag: AudioTag,
) -> tuple[float, list[ScoreFactor]] | None:
    """None = not recommendable (no usable source or no language match)."""
    if language_rank is not None:
        language = _factor(
            "language",
            max(15, 30 - 5 * (language_rank - 1)),
            30,
            f"The original language is your learning language #{language_rank}.",
        )
    elif audio_only:
        language = _factor(
            "language", 15, 30, "Only the audio includes one of your learning languages."
        )
    else:
        return None

    if text_track is TextTrackStatus.FULL:
        source = _factor("source_quality", 30, 30, "A full text subtitle track is available.")
    elif bazarr_and_whisper:
        source = _factor(
            "source_quality",
            22,
            30,
            "No full text track yet: Bazarr can fetch subtitles to fuse with a Whisper "
            "transcription (Hybrid).",
        )
    elif whisper:
        source = _factor(
            "source_quality", 15, 30, "No full text track: Whisper will transcribe the audio."
        )
    elif ocr:
        source = _factor("source_quality", 8, 30, "Only image subtitles: they need OCR.")
    else:
        return None

    limit = job_limit_usd or 10
    if estimate_usd is None:
        cost = _factor(
            "cost", 7.5, 15, "The translation model has no price, so the cost is unknown."
        )
    else:
        cost = _factor(
            "cost",
            15 * (1 - min(1.0, estimate_usd / limit)),
            15,
            f"Estimated ${estimate_usd:.2f} of a ${limit:.2f} per-job limit.",
        )

    if rating is None or votes is None:
        popularity = _factor("popularity", 5, 15, "Sonarr or Radarr has no rating for it.")
    else:
        popularity = _factor(
            "popularity",
            15 * rating / 10 * min(1.0, math.log10(votes + 1) / 4),
            15,
            f"Rated {rating:.1f}/10 from {votes:,} votes.",
        )

    audio = {
        "match": _factor("audio_language", 10, 10, "An audio track is tagged with the language."),
        "untagged": _factor("audio_language", 5, 10, "The audio tracks have no language tags."),
        "other": _factor("audio_language", 0, 10, "The audio tracks are in other languages."),
    }[audio_tag]
    factors = [language, source, cost, popularity, audio]
    return round(sum(f.points for f in factors), 2), factors


def poster_url(kind: str, row: Movie | Series) -> str | None:
    """Parlarr's cover proxy path under /api/v1 (as the library resources give it)."""
    return f"/mediacover/{kind}/{row.id}/poster" if row.poster_url else None


def title_name(kind: str, row: Movie | Series) -> str:
    return display_title("movie", row.title, row.year) if kind == "movie" else row.title


async def _all_titles(session: AsyncSession) -> list[tuple[TitleKind, int]]:
    movies = await session.scalars(sa.select(Movie.id))
    series = await session.scalars(sa.select(Series.id))
    return [("movie", i) for i in movies] + [("series", i) for i in series]


async def compute(
    session: AsyncSession,
) -> list[tuple[TitleState, float, list[ScoreFactor], ItemEstimate]]:
    """Every recommendable title with its score, factors and estimate (not stored)."""
    service = get_service()
    learning = [item.code for item in service.get_cached(LanguagesSettings).learning_languages]
    if not learning:
        return []
    job_limit = service.get_cached(BudgetsSettings).job_limit_usd
    options = await source_options(session)
    open_files: list[tuple[TitleState, list[str]]] = []
    for state in (await title_states(await _all_titles(session), session)).values():
        language = state.flags.learning_language
        # A file that a free re-render brings up to date (edited cues, changed style) is not a
        # recommendation: Generate fixes it without transcription or translation.
        files = [
            f.file.path
            for f in state.files
            if f.generation in OPEN and not f.blocklisted and f.rerender_cue_set_id is None
        ]
        if state.flagged and language is not None and files:
            open_files.append((state, files))
    estimates = iter(
        await estimate_items(
            [
                (path, state.flags.learning_language)
                for state, files in open_files
                for path in files
            ],
            session,
        )
    )
    found = []
    for state, files in open_files:
        language = state.flags.learning_language or ""
        estimate = total([next(estimates) for _ in files])
        effective = state.row.language_override or state.row.original_language
        audio = state.flags.audio_languages
        result = score(
            language_rank=learning.index(effective) + 1 if effective in learning else None,
            audio_only=effective not in learning,
            text_track=state.flags.text_track,
            bazarr_and_whisper=options.bazarr_and_whisper,
            whisper=options.whisper,
            ocr=options.ocr and state.flags.text_track is TextTrackStatus.IMAGE_ONLY,
            estimate_usd=estimate.cost_usd,
            job_limit_usd=job_limit,
            rating=state.row.rating,
            votes=state.row.votes,
            audio_tag="match" if language in audio else "untagged" if not audio else "other",
        )
        if result is not None:
            found.append((state, result[0], result[1], estimate))
    return found


async def refresh(session: AsyncSession) -> events.RecommendationsNew:
    """Recompute the table: update kept rows, insert new ones, delete the rest. Returns the rows
    no ``recommendations.new`` event has announced yet and marks them announced; the caller
    publishes the event after the commit."""
    global _covered
    _covered = _requested  # requests made from here on need another refresh (request_refresh)
    now = utcnow()
    existing = {
        (row.title_kind, row.title_id, row.language): row
        for row in await session.scalars(sa.select(RecommendationRow))
    }
    fresh: list[events.RecommendationItem] = []
    for state, points, factors, estimate in await compute(session):
        language = state.flags.learning_language or ""
        key = (state.kind, state.row.id, language)
        row = existing.pop(key, None)
        values = {
            "score": points,
            "factors": [f.model_dump(mode="json") for f in factors],
            "estimate": estimate.model_dump(mode="json"),
            "computed_at": now,
        }
        if row is None:
            row = RecommendationRow(
                title_kind=state.kind, title_id=state.row.id, language=language, first_seen_at=now
            )
            session.add(row)
        for name, value in values.items():
            setattr(row, name, value)
        if not row.notified:
            row.notified = True
            fresh.append(
                events.RecommendationItem(
                    title_kind=state.kind,
                    title_id=state.row.id,
                    title=title_name(state.kind, state.row),
                    language=language,
                    score=points,
                )
            )
    for row in existing.values():
        await session.delete(row)
    fresh.sort(key=lambda item: -item.score)
    return events.RecommendationsNew(count=len(fresh), items=fresh)


async def resources(
    rows: Sequence[RecommendationRow], session: AsyncSession
) -> list[Recommendation]:
    """API resources with the titles and their live flags (a row whose title is gone is
    skipped)."""
    states = await title_states(
        [("movie" if r.title_kind == "movie" else "series", r.title_id) for r in rows], session
    )
    found = []
    for row in rows:
        state = states.get((row.title_kind, row.title_id))
        if state is None:
            continue
        found.append(
            Recommendation(
                id=row.id,
                title_kind=state.kind,
                title_id=row.title_id,
                title=title_name(state.kind, state.row),
                year=state.row.year,
                language=row.language,
                score=row.score,
                factors=[ScoreFactor.model_validate(f) for f in row.factors],
                estimate=ItemEstimate.model_validate(row.estimate),
                poster_url=poster_url(state.kind, state.row),
                flags=state.flags,
            )
        )
    return found


# --- refresh triggers (started from api/lifespan.py, step 12) ---

_pending: set[asyncio.Task[None]] = set()
_requested = 0  # request_refresh calls so far
_covered = 0  # the value of _requested when the latest refresh started
_after_sync = False  # a library sync ended with probes left: refresh once the last one ends


async def request_refresh(delay: float = 0.0) -> None:
    """Enqueue the ``recommendations_refresh`` task's job. A queued job is reused; a running one
    may have read the library before this request, so its completion requests another refresh
    (``_on_event``)."""
    global _requested
    if delay:
        await asyncio.sleep(delay)
    _requested += 1  # before the lookup: a refresh that starts after it sees this request
    await queue.enqueue(
        JobType.RECOMMENDATIONS_REFRESH,
        TaskPayload(),
        title="Refresh recommendations",
        requested_by=RequestedBy.SYSTEM,
        priority=Priority.LOW,
        dedupe_key="task:recommendations_refresh",
    )


async def _on_event(event: events.Event) -> None:
    global _after_sync
    if event.type is events.EventType.LIBRARY_SYNC_FINISHED:
        # Set before the check, so a last probe ending while it runs still refreshes at once.
        _after_sync = True
        if not await _probes_left():
            _after_sync = False
        await request_refresh()
        return
    job_type = event.data.get("job", {}).get("type")
    if job_type == JobType.GENERATE and event.type is events.EventType.JOB_COMPLETED:
        await request_refresh()
    elif job_type == JobType.RECOMMENDATIONS_REFRESH:
        if _requested > _covered:  # requested while it ran: it may have missed the change
            await request_refresh()
    elif job_type == JobType.PROBE:
        if _after_sync and not await _probes_left():
            # The last probe a sync left behind: refresh now, so the scores reflect every probe
            # without waiting for the debounce (issue #95).
            _after_sync = False
            await stop()
            await request_refresh()
        elif not _pending:
            task = asyncio.create_task(request_refresh(PROBE_DEBOUNCE_S))
            _pending.add(task)
            task.add_done_callback(_pending.discard)


async def _probes_left() -> bool:
    """Whether another probe job is queued or running."""
    async with session_scope() as session:
        left = await session.scalar(
            sa.select(Job.id)
            .where(Job.type == JobType.PROBE, Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
            .limit(1)
        )
    return left is not None


def start() -> list[Callable[[], None]]:
    """Refresh after each library sync and each completed generate job, and again after a
    refresh (completed or failed) that was requested while it ran. Probe jobs (completed or
    failed) refresh at most once per ``PROBE_DEBOUNCE_S``, except the last of the probes a sync
    left queued or running, which refreshes at once. Returns the unsubscribe functions
    (``stop`` cancels a pending debounced refresh)."""
    return [
        events.bus.on(events.EventType.LIBRARY_SYNC_FINISHED, _on_event),
        events.bus.on(events.EventType.JOB_COMPLETED, _on_event),
        events.bus.on(events.EventType.JOB_FAILED, _on_event),
    ]


async def stop() -> None:
    """Cancel the pending debounced refresh and wait for it (shutdown, after the event handlers
    are drained, so none can start another; issue #82). The request counters start over, so
    requests left from one app lifetime never trigger a follow-up refresh in the next."""
    global _requested, _covered, _after_sync
    _requested = _covered = 0
    _after_sync = False
    tasks = list(_pending)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

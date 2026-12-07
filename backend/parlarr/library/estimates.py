"""Cost and time estimates for files that have not been generated yet (02-contracts.md section 12,
spec section 1 lesson 10: show estimates before running).

Nothing is probed or read here: the source kind is the pipeline's metadata-only plan on the stored
probe, with the sidecar subtitles a directory listing finds now; the cue count comes from the
planned text track's cue count in the stored gate verdicts (else its reference count: the most
cues of another text track), else from the runtime (``translate.cost.estimate_cue_count``); the
cost from ``translate.cost`` with the current price table; the time from the speed of recent jobs.

Bazarr is never asked (a request per file): for a file with a Sonarr or Radarr id (the ids a
job asks Bazarr with), the plan counts the current non-forced text sidecar in the language as
the subtitle Bazarr lists (Bazarr stores its subtitles next to the video by default and lists
the ones it finds there), and no such sidecar as Bazarr having none. A file without an *arr id
is one a job cannot ask Bazarr about: the plan gets no Bazarr subtitle and no search, as the
job does (issue #130). A job asks Bazarr to search only when it is the primary or Hybrid
reference candidate and lists nothing; the estimate's time then includes the search's
worst-case wait (``SEARCH_WAIT_SECONDS``), and a search that finds a subtitle makes the job use
it instead of the planned source.

Limits, where the estimate and the job can differ:

- A sidecar Bazarr does not list, though the file has an *arr id (Bazarr has not indexed a
  subtitle the user added yet, or no Bazarr connection is linked to that *arr): with Bazarr
  before Sidecar in the priority list, the estimate plans it as the Bazarr subtitle with no
  wait, while the job finds Bazarr listing nothing, searches (waiting up to
  ``SEARCH_WAIT_SECONDS``; none when Bazarr does not know the file) and falls back to the
  sidecar.
- A subtitle Bazarr keeps outside the video's folder (its subtitle-folder setting, or another
  base name) is not seen, so for such a file the estimate plans the source a job would use
  without it, plus the search wait.
"""

import asyncio
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from pydantic import PrivateAttr
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.errors import ParlarrError
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.scripts import needs_transliteration
from parlarr.db.models.jobs import Job, JobStage
from parlarr.db.models.library import Connection, Episode, MediaFile
from parlarr.db.models.pipeline import GeneratedFile, ProbeResultRow
from parlarr.db.session import session_scope
from parlarr.integrations import bazarr
from parlarr.jobs.payloads import GeneratePayload, JobStatus, JobType, StageStatus
from parlarr.library import overrides
from parlarr.library.flags import chunks, stored_verdicts
from parlarr.pipeline.cli import DEFAULT_AVG_CHARS
from parlarr.pipeline.context import live_snapshot
from parlarr.pipeline.select import (
    TitleOverrides,
    build_plan,
    priority_of,
    transcription_configured,
)
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.sources import SourceKind, SourcesSettings
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.settings.service import get_service
from parlarr.sources import ocr
from parlarr.sources.models import ProbeResult, TrackRef
from parlarr.sources.sidecars import discover_sidecars
from parlarr.translate.cost import estimate_cue_count, estimate_translation, refresh_local_server

# Without history: a remote whisper-server on a small GPU transcribes about 4x faster than real
# time, and translation takes about half a second per cue with the default concurrency.
DEFAULT_TRANSCRIBE_FACTOR = 0.25  # seconds of transcription per second of audio
DEFAULT_TRANSLATE_S_PER_CUE = 0.5
HISTORY_JOBS = 20  # completed stages the speed factors are averaged over


class ItemEstimate(CamelModel):
    cue_count: int
    cost_usd: float | None
    low_usd: float | None
    high_usd: float | None
    # transcription (history-based speed factor) + translation time + the worst-case wait of
    # a Bazarr search when the job would search
    duration_seconds: int
    source_kind: SourceKind | None
    # The same time per pipeline stage id (the Bazarr search waits in select); a generate job
    # seeds its ETA with it (issue #174). Not part of the API.
    _stage_seconds: dict[str, float] = PrivateAttr(default_factory=dict)

    @property
    def stage_seconds(self) -> dict[str, float]:
        return self._stage_seconds


@dataclass(frozen=True)
class SourceOptions:
    """Which non-subtitle sources the settings allow (enabled in the priority list and
    configured)."""

    whisper: bool
    bazarr_and_whisper: bool  # hybrid after a Bazarr fetch
    ocr: bool


async def source_options(session: AsyncSession) -> SourceOptions:
    service = get_service()
    enabled = {i.kind for i in service.get_cached(SourcesSettings).priority if i.enabled}
    whisper = SourceKind.WHISPER in enabled and transcription_configured(
        service.get_cached(TranscriptionSettings)
    )
    bazarr = await session.scalar(
        sa.select(Connection.id).where(Connection.kind == "bazarr", Connection.enabled).limit(1)
    )
    return SourceOptions(
        whisper=whisper,
        bazarr_and_whisper=whisper and bazarr is not None and SourceKind.HYBRID in enabled,
        ocr=SourceKind.OCR in enabled,
    )


@dataclass(frozen=True)
class Speeds:
    transcribe_factor: float
    translate_s_per_cue: float


def _seconds(start: datetime | None, end: datetime | None) -> float:
    return (end - start).total_seconds() if start and end else 0.0


async def history_speeds(session: AsyncSession) -> Speeds:
    """Speed of the last completed ``transcribe`` and ``translate`` stages of generate jobs."""

    def stages(name: str, column: Any) -> Any:
        return (
            sa.select(JobStage.started_at, JobStage.finished_at, column)
            .join(Job, Job.id == JobStage.job_id)
            .where(
                Job.type == JobType.GENERATE,
                Job.status == JobStatus.COMPLETED,
                JobStage.stage == name,
                JobStage.status == StageStatus.COMPLETED,
            )
            .order_by(JobStage.finished_at.desc())
            .limit(HISTORY_JOBS)
        )

    spent = audio = 0.0
    query = stages("transcribe", ProbeResultRow.duration_ms).join(
        ProbeResultRow, ProbeResultRow.video_path == Job.video_path
    )
    for start, end, duration_ms in await session.execute(query):
        if duration_ms and duration_ms > 0:
            spent += _seconds(start, end)
            audio += duration_ms / 1000
    translated = cues = 0.0
    for start, end, result in await session.execute(stages("translate", Job.result)):
        count = (result or {}).get("cue_count")
        if isinstance(count, int) and count > 0:
            translated += _seconds(start, end)
            cues += count
    return Speeds(
        transcribe_factor=spent / audio if spent and audio else DEFAULT_TRANSCRIBE_FACTOR,
        translate_s_per_cue=translated / cues
        if translated and cues
        else DEFAULT_TRANSLATE_S_PER_CUE,
    )


class _UnaskedBazarr:
    """The plan's Bazarr answer without a request (see the module docstring): for a file with
    an *arr id (``managed``), the non-forced text sidecar in the language (non-SDH first, as
    Bazarr lists them), else no subtitle; for one without, no subtitle and no search, as a job
    cannot ask Bazarr about it. ``would_search`` records that a job would ask Bazarr to search
    for this file."""

    def __init__(self, *, managed: bool) -> None:
        self.managed = managed
        self.would_search = False

    async def find(
        self, probe: ProbeResult, language: str, work_dir: Path | None, *, search: bool
    ) -> TrackRef | None:
        if not self.managed:
            return None
        listed = sorted(
            (s for s in probe.sidecars if s.language == language and s.is_text and not s.forced),
            key=lambda s: s.hearing_impaired,
        )
        if listed:
            return TrackRef(origin="bazarr", path=listed[0].path)
        self.would_search = self.would_search or search
        return None


def _current(
    path: str, row: ProbeResultRow | None, runtime_ms: int | None, generated: Collection[str]
) -> ProbeResult:
    """The stored probe (without one: no tracks) with the sidecar subtitles a directory listing
    finds now: one added later, such as a Bazarr download, leaves the video's size and mtime
    unchanged (no ffprobe; Parlarr's own outputs excluded). Blocking IO."""
    probe = (
        ProbeResult.model_validate(row.data)
        if row is not None
        else ProbeResult(
            video_path=path,
            size=0,
            mtime_ns=0,
            duration_ms=runtime_ms,
            format_name=None,
            tracks=[],
            sidecars=[],
        )
    )
    try:
        sidecars = discover_sidecars(Path(path), exclude=generated)
    except OSError:  # the folder is not reachable from here
        return probe
    return probe.model_copy(update={"sidecars": sidecars})


async def estimate_items(
    items: Sequence[tuple[str, str | None]],
    session: AsyncSession,
    *,
    force_kind: SourceKind | None = None,
    force_track: TrackRef | None = None,
) -> list[ItemEstimate]:
    """``estimate_item`` for many ``(video path, language)`` pairs. The probes, runtimes,
    generated files and per-title or per-connection priority overrides are read in bulk (a
    fixed set of queries per chunk of paths); each file also costs a directory listing (in a
    worker thread) for its current sidecar subtitles.

    The source kind is the metadata-only plan the pipeline's ``build_plan`` makes (as
    ``preview_plan`` does), with the file's effective priority list; a Hybrid or Whisper plan
    adds the transcription time, and Hybrid adds the fusion pass to the cost. ``force_kind``
    and ``force_track`` force the plan as a generate job's payload does."""
    snapshot = live_snapshot()
    await refresh_local_server(snapshot.translation.openai_compatible.base_url)  # off the loop
    speeds = await history_speeds(session)
    configs = list(
        await session.scalars(
            sa.select(Connection.config).where(Connection.kind == "bazarr", Connection.enabled)
        )
    )
    # BazarrConfig.search_on_missing defaults to True (configs are stored in snake_case).
    searching = any((c or {}).get("search_on_missing", True) for c in configs)
    transcription_ok = transcription_configured(snapshot.transcription)
    installed: set[str] | None = None
    tesseract_asked = False
    paths = sorted({path for path, _ in items})
    probes: dict[str, ProbeResultRow] = {}
    runtimes: dict[str, int | None] = {}
    managed: set[str] = set()  # files with the *arr id a job asks Bazarr with
    generated: dict[str, list[str]] = {}
    titles: dict[str, TitleOverrides] = {}
    for part in chunks(paths):
        for found in await session.scalars(
            sa.select(ProbeResultRow).where(ProbeResultRow.video_path.in_(part))
        ):
            probes[found.video_path] = found
        # The ids ``bazarr._arr_ids`` reads: the movie's, or the first linked episode's.
        has_ids = sa.case(
            (MediaFile.kind == "movie", MediaFile.movie_id.is_not(None)),
            else_=sa.exists().where(Episode.media_file_id == MediaFile.id),
        )
        for path, runtime, ids in await session.execute(
            sa.select(MediaFile.path, MediaFile.runtime_ms, has_ids).where(MediaFile.path.in_(part))
        ):
            runtimes[path] = runtime
            if ids:
                managed.add(path)
        titles |= await overrides.lookup_many(part, session)
        for video, output in await session.execute(
            sa.select(GeneratedFile.video_path, GeneratedFile.path).where(
                GeneratedFile.video_path.in_(part)
            )
        ):
            generated.setdefault(video, []).append(output)

    estimates: list[ItemEstimate] = []
    for path, code in items:
        row = probes.get(path)
        duration = (row.duration_ms if row else None) or runtimes.get(path)
        language = get_language(code) if code else None
        known: int | None = None
        kind: SourceKind | None = None
        search_wait = 0.0  # a job's Bazarr search waits up to this long for the result
        if language is not None:
            probe = await asyncio.to_thread(
                _current, path, row, runtimes.get(path), generated.get(path, [])
            )
            priority = priority_of(titles.get(path, TitleOverrides()), snapshot.sources.priority)
            ocr_ok = False
            if any(i.kind is SourceKind.OCR and i.enabled for i in priority):
                if not tesseract_asked:
                    installed, tesseract_asked = await ocr.tesseract_languages(), True
                ocr_ok = installed is not None and (
                    ocr.traineddata(language.code, snapshot.sources.ocr) in installed
                )
            lookup = _UnaskedBazarr(managed=path in managed) if configs else None
            try:
                plan = await build_plan(
                    probe,
                    language,
                    priority,
                    snapshot,
                    transcription_ok=transcription_ok,
                    bazarr=lookup,
                    force_kind=force_kind,
                    force_track=force_track,
                    track_cues=None,
                    work_dir=None,
                    ocr_ok=ocr_ok,
                )
            except ParlarrError:  # no usable source
                plan = None
            if plan is not None:
                kind = plan.primary.kind
                # The cues come from the text track (Hybrid: its reference); the stored verdicts
                # hold the counts a job read, the plan's metadata-only ones the probe's hints.
                # Without a count, the track's reference count (the most cues of another text
                # track) is closer than one guessed from the runtime.
                text = (plan.reference or plan.primary).ref
                if text is not None and kind is not SourceKind.WHISPER:
                    verdicts = plan.verdicts
                    if row is not None:
                        verdicts = stored_verdicts(row, language.code, snapshot.sources) + verdicts
                    # The planned Bazarr subtitle is a sidecar file: its verdicts count too.
                    keys = {text.key(), f"sidecar:{text.path}"}
                    track = [v for v in verdicts if v.ref.key() in keys]
                    known = next((v.cue_count for v in track if v.cue_count), None) or next(
                        (v.reference_cue_count for v in track if v.reference_cue_count), None
                    )
            if lookup is not None and lookup.would_search and searching:
                search_wait = bazarr.SEARCH_WAIT_SECONDS
        learning = snapshot.languages.learning(language.code) if language else None
        cost = estimate_translation(
            cue_count=estimate_cue_count(duration, known),
            avg_chars=DEFAULT_AVG_CHARS,
            settings=snapshot.translation,
            translit=bool(
                language
                and learning
                and learning.transliteration
                and needs_transliteration(language.script)
            ),
            hybrid=kind is SourceKind.HYBRID,
            source_language=language.code if language else None,
        )
        stages: dict[str, float] = {
            StageId.SELECT: search_wait,
            StageId.TRANSLATE: cost.cue_count * speeds.translate_s_per_cue,
        }
        if kind in (SourceKind.WHISPER, SourceKind.HYBRID) and duration:
            stages[StageId.TRANSCRIBE] = duration / 1000 * speeds.transcribe_factor
        estimate = ItemEstimate(
            cue_count=cost.cue_count,
            cost_usd=cost.cost_usd,
            low_usd=cost.low_usd,
            high_usd=cost.high_usd,
            duration_seconds=round(sum(stages.values())),
            source_kind=kind,
        )
        estimate._stage_seconds = stages
        estimates.append(estimate)
    return estimates


async def estimate_item(
    video_path: str,
    language: str,
    session: AsyncSession,
    *,
    force_kind: SourceKind | None = None,
    force_track: TrackRef | None = None,
) -> ItemEstimate:
    """One file's estimate, with a generate job's forced source and track."""
    return (
        await estimate_items(
            [(video_path, language or None)],
            session,
            force_kind=force_kind,
            force_track=force_track,
        )
    )[0]


def total(estimates: Sequence[ItemEstimate]) -> ItemEstimate:
    """Sum of several estimates (a series' remaining files); the cost is unknown when any is,
    and the source kind is the most common one."""
    kinds = [e.source_kind for e in estimates if e.source_kind is not None]

    def add(values: list[float | None]) -> float | None:
        return None if any(v is None for v in values) else sum(v or 0.0 for v in values)

    return ItemEstimate(
        cue_count=sum(e.cue_count for e in estimates),
        cost_usd=add([e.cost_usd for e in estimates]),
        low_usd=add([e.low_usd for e in estimates]),
        high_usd=add([e.high_usd for e in estimates]),
        duration_seconds=sum(e.duration_seconds for e in estimates),
        source_kind=Counter(kinds).most_common(1)[0][0] if kinds else None,
    )


async def stage_seconds(payload: GeneratePayload) -> dict[str, float]:
    """``pipeline.runner``'s estimator: the time per stage of a generate job's estimate, which
    seeds its queue ETA (issue #174)."""
    async with session_scope() as session:
        estimate = await estimate_item(
            payload.video_path,
            payload.language or "",
            session,
            force_kind=payload.source,
            force_track=payload.track,
        )
    return estimate.stage_seconds

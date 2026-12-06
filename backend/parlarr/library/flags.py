"""Flags and badge data for movies and series (spec section 7 "Flagging", 02-contracts.md section
12, 01-architecture.md section 5 step 7).

A title is *flagged* when its effective language differs from the native language or, with
``languages.flag_audio_languages``, when its audio includes a learning language. Per media file
the module derives the text-track status (from the stored probe and its gate verdicts; files are
never probed here), the generation status (active jobs, registered outputs, the last job) and the
blocklist state; series aggregate their episode files.
"""

import asyncio
import os
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import BlocklistEntry, Job
from parlarr.db.models.library import MediaFile, Movie, Series
from parlarr.db.models.pipeline import CueSet, GeneratedFile, ProbeResultRow
from parlarr.jobs.payloads import ACTIVE, JobStatus, JobType
from parlarr.pipeline.language import audio_languages
from parlarr.pipeline.outputs import current_style_hashes, style_changed
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.sections.sources import SourcesSettings
from parlarr.settings.service import get_service
from parlarr.sources import gate
from parlarr.sources.models import ProbeResult, TrackVerdict, VerdictCode


class TextTrackStatus(StrEnum):
    FULL = "full"
    FORCED_ONLY = "forced_only"
    IMAGE_ONLY = "image_only"
    NONE = "none"
    UNKNOWN = "unknown"


class GenerationStatus(StrEnum):
    NONE = "none"
    QUEUED = "queued"
    RUNNING = "running"
    GENERATED = "generated"
    OUT_OF_DATE = "out_of_date"
    FAILED = "failed"


class TitleFlags(CamelModel):
    foreign: bool  # effective language != native
    learning_language: str | None  # matched learning language
    audio_languages: list[str]
    text_track: TextTrackStatus  # series: best status across episode files
    needs_whisper: bool  # no accepted text source
    generation: GenerationStatus  # series: worst across files that have outputs or jobs
    last_generated_at: datetime | None
    blocklisted: bool
    file_counts: dict[str, int] | None  # series only: counts per GenerationStatus value


type TitleKind = Literal["movie", "series"]
type TitleKey = tuple[str, int]

# Best first (series take the best text track of their files).
TEXT_RANK = [
    TextTrackStatus.FULL,
    TextTrackStatus.FORCED_ONLY,
    TextTrackStatus.IMAGE_ONLY,
    TextTrackStatus.UNKNOWN,
    TextTrackStatus.NONE,
]
# Worst first (series show the worst status of their files that have outputs or jobs).
GENERATION_RANK = [
    GenerationStatus.FAILED,
    GenerationStatus.OUT_OF_DATE,
    GenerationStatus.RUNNING,
    GenerationStatus.QUEUED,
    GenerationStatus.GENERATED,
    GenerationStatus.NONE,
]
# Rejections that mean "there is a text track, but it is forced or partial".
_PARTIAL = {
    VerdictCode.FORCED_FLAG,
    VerdictCode.TITLE_KEYWORD,
    VerdictCode.LOW_CUE_RATIO,
    VerdictCode.TOO_FEW_CUES,
}
CHUNK = 500  # values per IN (...) list; SQLite and asyncpg cap bound parameters


@dataclass
class FileState:
    file: MediaFile
    text_track: TextTrackStatus
    generation: GenerationStatus
    last_generated_at: datetime | None
    blocklisted: bool
    # Out of date only because the cues were edited or the style changed (the video and the
    # outputs on disk are as written): a free re-render of this cue set brings it up to date.
    rerender_cue_set_id: int | None = None


@dataclass
class TitleState:
    kind: TitleKind
    row: Movie | Series
    language: str | None  # learning language, else effective language
    flags: TitleFlags
    files: list[FileState] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return self.flags.foreign or self.flags.learning_language is not None


def chunks[T](values: Sequence[T]) -> Iterator[Sequence[T]]:
    for start in range(0, len(values), CHUNK):
        yield values[start : start + CHUNK]


def text_track_status(verdicts: Iterable[TrackVerdict]) -> TextTrackStatus:
    found = list(verdicts)
    if any(v.accepted and v.usable_as == "text" for v in found):
        return TextTrackStatus.FULL
    if any(v.usable_as != "ocr" and any(r.code in _PARTIAL for r in v.reasons) for v in found):
        return TextTrackStatus.FORCED_ONLY
    if any(
        v.usable_as == "ocr"
        or any(
            r.code in (VerdictCode.IMAGE_NEEDS_OCR, VerdictCode.OCR_UNAVAILABLE) for r in v.reasons
        )
        for v in found
    ):
        return TextTrackStatus.IMAGE_ONLY
    return TextTrackStatus.NONE


def stored_verdicts(
    row: ProbeResultRow, language: str, sources: SourcesSettings
) -> list[TrackVerdict]:
    """Stored verdicts for the language, else the metadata-only gate on the stored probe."""
    stored = row.verdicts.get(language)
    if stored is not None:
        return [TrackVerdict.model_validate(item) for item in stored]
    try:
        return gate.evaluate(
            ProbeResult.model_validate(row.data),
            language,
            None,
            sources.quality_gate,
            bilingual_split=sources.bilingual_split,
            ocr_available=False,
        )
    except Exception:  # an unknown language code or a probe stored by an older version
        return []


def _output_ok(
    row: GeneratedFile,
    edited_at: datetime | None,
    rendered_at: datetime | None,
    style_hashes: Mapping[str, str] | None = None,
) -> bool:
    """Up to date (01-architecture.md section 5 step 7), judged with ``stat`` only: the output
    exists with its registered size, the video has its registered size and mtime, the cues
    were not edited after rendering and the style is still the one in ``style_hashes`` for its
    layout. Blocking IO."""
    try:
        if os.stat(row.path).st_size != row.size:
            return False
        video = os.stat(row.video_path)
    except OSError:
        return False
    if (video.st_size, video.st_mtime_ns) != (row.video_size, row.video_mtime_ns):
        return False
    if style_changed(row, style_hashes):
        return False
    return edited_at is None or (rendered_at is not None and edited_at <= rendered_at)


def _rerenderable(row: GeneratedFile) -> bool:
    """A stale output that a re-render of its cue set can replace: the video is unchanged and
    the file is missing or still has its registered size (not edited). Blocking IO."""
    try:
        video = os.stat(row.video_path)
    except OSError:
        return False
    if row.cue_set_id is None or (video.st_size, video.st_mtime_ns) != (
        row.video_size,
        row.video_mtime_ns,
    ):
        return False
    try:
        return os.stat(row.path).st_size == row.size
    except FileNotFoundError:
        return True
    except OSError:
        return False


type OutputInfo = tuple[GeneratedFile, datetime | None, datetime | None]


async def _outputs(session: AsyncSession, paths: Sequence[str]) -> dict[str, list[OutputInfo]]:
    found: dict[str, list[OutputInfo]] = defaultdict(list)
    for part in chunks(paths):
        rows = await session.execute(
            sa.select(GeneratedFile, CueSet.edited_at, CueSet.rendered_at)
            .outerjoin(CueSet, CueSet.id == GeneratedFile.cue_set_id)
            .where(GeneratedFile.video_path.in_(part))
        )
        for output, edited_at, rendered_at in rows:
            found[output.video_path].append((output, edited_at, rendered_at))
    return found


async def _jobs(session: AsyncSession, paths: Sequence[str]) -> dict[str, list[Job]]:
    """Generate jobs per video path, newest first."""
    found: dict[str, list[Job]] = defaultdict(list)
    for part in chunks(paths):
        jobs = await session.scalars(
            sa.select(Job)
            .where(Job.type == JobType.GENERATE, Job.video_path.in_(part))
            .order_by(Job.id.desc())
        )
        for job in jobs:
            found[job.video_path or ""].append(job)
    return found


def _for_language[T](items: Iterable[T], language: str | None, of: str) -> list[T]:
    """Items for ``language`` (jobs without a language too); every item when it is unknown."""
    if language is None:
        return list(items)
    return [i for i in items if getattr(i, of) in (language, None)]


def file_generation(
    jobs: Sequence[Job], outputs: Sequence[OutputInfo], ok: Sequence[bool]
) -> GenerationStatus:
    """Active job first, then registered outputs, then the outcome of the last job."""
    active = [j for j in jobs if j.status in ACTIVE]
    if any(j.status == JobStatus.RUNNING for j in active):
        return GenerationStatus.RUNNING
    if active:
        return GenerationStatus.QUEUED
    if outputs:
        return GenerationStatus.GENERATED if all(ok) else GenerationStatus.OUT_OF_DATE
    if jobs and jobs[0].status == JobStatus.FAILED:
        return GenerationStatus.FAILED
    return GenerationStatus.NONE


def _matched_language(
    effective: str | None, audio: Sequence[str], settings: LanguagesSettings
) -> str | None:
    learning = [item.code for item in settings.learning_languages]
    if effective in learning:
        return effective
    if settings.flag_audio_languages:
        return next((code for code in learning if code in audio), None)
    return None


async def title_states(
    titles: Sequence[tuple[TitleKind, int]],
    session: AsyncSession,
    for_language: str | None = None,
) -> dict[TitleKey, TitleState]:
    """Flags plus per-file states for the given titles (unknown ids are left out). Text tracks
    and generation are judged for ``for_language`` when given, else for each title's learning
    language, else its effective language."""
    languages = get_service().get_cached(LanguagesSettings)
    sources = get_service().get_cached(SourcesSettings)
    rows: dict[TitleKey, Movie | Series] = {}
    files: dict[TitleKey, list[MediaFile]] = defaultdict(list)
    for part in chunks(sorted({i for k, i in titles if k == "movie"})):
        for movie in await session.scalars(sa.select(Movie).where(Movie.id.in_(part))):
            rows[("movie", movie.id)] = movie
        for media in await session.scalars(
            sa.select(MediaFile).where(MediaFile.movie_id.in_(part)).order_by(MediaFile.id)
        ):
            files[("movie", media.movie_id or 0)].append(media)
    for part in chunks(sorted({i for k, i in titles if k == "series"})):
        for series in await session.scalars(sa.select(Series).where(Series.id.in_(part))):
            rows[("series", series.id)] = series
        for media in await session.scalars(
            sa.select(MediaFile).where(MediaFile.series_id.in_(part)).order_by(MediaFile.id)
        ):
            files[("series", media.series_id or 0)].append(media)
    paths = sorted({f.path for group in files.values() for f in group})
    probes: dict[str, ProbeResultRow] = {}
    blocked: dict[str, set[str | None]] = defaultdict(set)
    for path_part in chunks(paths):
        for probe_row in await session.scalars(
            sa.select(ProbeResultRow).where(ProbeResultRow.video_path.in_(path_part))
        ):
            probes[probe_row.video_path] = probe_row
        for path, language in await session.execute(
            sa.select(BlocklistEntry.video_path, BlocklistEntry.language).where(
                BlocklistEntry.video_path.in_(path_part)
            )
        ):
            blocked[path].add(language)
    outputs = await _outputs(session, paths)
    jobs = await _jobs(session, paths)

    def judge() -> tuple[dict[str, list[bool]], dict[str, list[bool]]]:
        """Per output: up to date, and (when stale) whether a re-render can replace it."""
        style = current_style_hashes()
        ok: dict[str, list[bool]] = {}
        redo: dict[str, list[bool]] = {}
        for path, infos in outputs.items():
            ok[path] = [_output_ok(*info, style) for info in infos]
            redo[path] = [g or _rerenderable(i[0]) for i, g in zip(infos, ok[path], strict=True)]
        return ok, redo

    ok, redo = await asyncio.to_thread(judge)

    states: dict[TitleKey, TitleState] = {}
    for key, row in rows.items():
        kind: TitleKind = "movie" if isinstance(row, Movie) else "series"
        effective = row.language_override or row.original_language
        audio: list[str] = []
        for media in files[key]:
            audio += media.audio_languages
            if media.path in probes:
                audio += audio_languages(ProbeResult.model_validate(probes[media.path].data))
        audio = list(dict.fromkeys(audio))
        learning = _matched_language(effective, audio, languages)
        language = for_language or learning or effective
        file_states: list[FileState] = []
        for media in files[key]:
            probe = probes.get(media.path)
            text = (
                TextTrackStatus.UNKNOWN
                if probe is None or language is None
                else text_track_status(stored_verdicts(probe, language, sources))
            )
            own = [
                (info, good, can)
                for info, good, can in zip(
                    outputs[media.path],
                    ok.get(media.path, []),
                    redo.get(media.path, []),
                    strict=True,
                )
                if language is None or info[0].language == language
            ]
            generated = [info[0].updated_at for info, _, _ in own]
            generation = file_generation(
                _for_language(jobs[media.path], language, "language"),
                [info for info, _, _ in own],
                [good for _, good, _ in own],
            )
            # One cue set behind every stale output, each replaceable by a re-render.
            stale = [(info[0].cue_set_id, can) for info, good, can in own if not good]
            sets = {cue_set for cue_set, _ in stale}
            rerender = None
            if generation is GenerationStatus.OUT_OF_DATE and len(sets) == 1:
                rerender = sets.pop() if all(can for _, can in stale) else None
            file_states.append(
                FileState(
                    file=media,
                    text_track=text,
                    generation=generation,
                    last_generated_at=max(generated, default=None),
                    blocklisted=bool(blocked[media.path] & {None, language}),
                    rerender_cue_set_id=rerender,
                )
            )
        states[key] = TitleState(
            kind=kind,
            row=row,
            language=language,
            flags=_aggregate(kind, effective, languages, learning, audio, file_states),
            files=file_states,
        )
    return states


def _aggregate(
    kind: TitleKind,
    effective: str | None,
    languages: LanguagesSettings,
    learning: str | None,
    audio: list[str],
    files: Sequence[FileState],
) -> TitleFlags:
    text = min((f.text_track for f in files), key=TEXT_RANK.index, default=TextTrackStatus.UNKNOWN)
    tracked = [f.generation for f in files if f.generation is not GenerationStatus.NONE]
    counts: dict[str, int] = {status.value: 0 for status in GenerationStatus}
    for f in files:
        counts[f.generation.value] += 1
    return TitleFlags(
        foreign=effective is not None and effective != languages.native_language,
        learning_language=learning,
        audio_languages=audio,
        text_track=text,
        needs_whisper=text
        in (TextTrackStatus.NONE, TextTrackStatus.FORCED_ONLY, TextTrackStatus.IMAGE_ONLY),
        generation=min(tracked, key=GENERATION_RANK.index, default=GenerationStatus.NONE),
        last_generated_at=max(
            (f.last_generated_at for f in files if f.last_generated_at), default=None
        ),
        blocklisted=bool(files) and all(f.blocklisted for f in files),
        file_counts=counts if kind == "series" else None,
    )


async def file_states(
    media_file_ids: Sequence[int], session: AsyncSession, language: str | None = None
) -> dict[int, FileState]:
    """State per media file id, judged as in ``title_states``."""
    keys: set[tuple[TitleKind, int]] = set()
    for part in chunks(sorted(set(media_file_ids))):
        for movie_id, series_id in await session.execute(
            sa.select(MediaFile.movie_id, MediaFile.series_id).where(MediaFile.id.in_(part))
        ):
            if movie_id is not None:
                keys.add(("movie", movie_id))
            elif series_id is not None:
                keys.add(("series", series_id))
    states = await title_states(sorted(keys), session, language)
    wanted = set(media_file_ids)
    return {f.file.id: f for state in states.values() for f in state.files if f.file.id in wanted}


async def compute_flags(
    titles: Sequence[tuple[TitleKind, int]], session: AsyncSession
) -> dict[TitleKey, TitleFlags]:
    return {key: state.flags for key, state in (await title_states(titles, session)).items()}

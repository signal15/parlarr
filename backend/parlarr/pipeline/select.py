"""Source selection: the effective priority list, the track-quality gate and the source plan
(01-architecture.md section 4.4, 02-contracts.md section 6.7, spec section 4).

Availability is decided once, here; a backend failure after ``select`` fails its stage instead
of switching to another source (D-A9).
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core.errors import ParlarrError
from parlarr.core.languages import Language, get_language
from parlarr.core.models import SourceCue
from parlarr.core.paths import PathNotAllowedError, resolve_within
from parlarr.db.models.pipeline import GeneratedFile, ProbeResultRow
from parlarr.db.session import dialect_insert, session_scope
from parlarr.jobs import payloads
from parlarr.pipeline.clean import clean_cues
from parlarr.pipeline.context import PipelineSnapshot, live_snapshot
from parlarr.pipeline.models import PreparedCue, SkippedSource, SourceChoice, SourcePlan
from parlarr.pipeline.outputs import check_targets, target_paths
from parlarr.settings.sections.output_style import LayoutMode
from parlarr.settings.sections.processing import CleaningConfig
from parlarr.settings.sections.sources import SourceKind, SourcePriorityItem
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.sources import gate, ocr, read
from parlarr.sources import probe as probing
from parlarr.sources.models import (
    ProbeResult,
    SourceError,
    TrackKind,
    TrackRef,
    TrackVerdict,
    VerdictCode,
)
from parlarr.sources.sidecars import discover_sidecars

log = logging.getLogger(__name__)

_INFORMATIONAL = {
    VerdictCode.LANGUAGE_UNTAGGED,
    VerdictCode.BILINGUAL_SPLIT,
    VerdictCode.HEARING_IMPAIRED,
}
_TEXT_KINDS = {SourceKind.EMBEDDED, SourceKind.SIDECAR, SourceKind.BAZARR}


# --- title-level lookups without a PR-12 dependency (D-A4) ---


@dataclass(frozen=True)
class TitleOverrides:
    language_override: str | None = None
    original_language: str | None = None
    layout_override: LayoutMode | None = None
    title_priority: list[SourcePriorityItem] | None = None  # title source_priority_override
    # owning connection's source_priority_override
    connection_priority: list[SourcePriorityItem] | None = None
    # The clean library title the prompts name as $title: "Invented Film (2021)" or
    # "Invented Show S01E02". None outside the synced library; never the file name (issue #9).
    title: str | None = None


TitleOverrideLookup = Callable[[str, AsyncSession], Awaitable[TitleOverrides]]


async def _no_overrides(video_path: str, session: AsyncSession) -> TitleOverrides:
    return TitleOverrides()


_lookup: TitleOverrideLookup = _no_overrides


def set_title_override_lookup(lookup: TitleOverrideLookup) -> None:
    """PR-16 registers the library implementation at start-up (one line in library/jobs.py).
    ``resolve_language``, ``effective_priority`` and the layout choice read only this lookup."""
    global _lookup
    _lookup = lookup


async def title_overrides(video_path: str, session: AsyncSession) -> TitleOverrides:
    return await _lookup(video_path, session)


async def library_title(video_path: str) -> str | None:
    """The title the translation provider may see for ``video_path``: the library title, or
    None when the file is not a synced library file (a CLI file, a file the library has not
    synced yet). The file name and path never stand in for it (issue #9)."""
    async with session_scope() as session:
        return (await title_overrides(video_path, session)).title


class BazarrLookup(Protocol):
    """Finds a subtitle Bazarr has for the file (asking it to search when configured), downloads
    it into ``work_dir`` and returns ``TrackRef(origin="bazarr", path=<the file>)``; PR-13
    implements it. ``work_dir`` is the job's existing ``tracks/`` folder: ``acquire`` reads the
    file from there, and ``sources.read.ref_path`` accepts a Bazarr path only inside it.

    ``search`` is True only when Bazarr is asked as the primary or as the Hybrid reference (no
    kind before it is available): only then may the lookup ask Bazarr to search and wait for
    the result, and never when ``work_dir`` is None (previews). Listing Bazarr as a display-only
    fallback passes False and has no side effects (issue #130)."""

    async def find(
        self, probe: ProbeResult, language: str, work_dir: Path | None, *, search: bool
    ) -> TrackRef | None: ...


_bazarr: BazarrLookup | None = None  # None until PR-13 registers its implementation


def set_bazarr_lookup(lookup: BazarrLookup | None) -> None:
    global _bazarr
    _bazarr = lookup


def bazarr_lookup() -> BazarrLookup | None:
    return _bazarr


async def effective_priority(
    video_path: str, session: AsyncSession, default: Sequence[SourcePriorityItem]
) -> list[SourcePriorityItem]:
    """Title override, then the owning connection's override, then ``sources.priority``."""
    return priority_of(await title_overrides(video_path, session), default)


def priority_of(
    overrides: TitleOverrides, default: Sequence[SourcePriorityItem]
) -> list[SourcePriorityItem]:
    """The precedence ``effective_priority`` applies, for overrides looked up in bulk."""
    return list(overrides.title_priority or overrides.connection_priority or default)


# --- probe cache (probe_results) ---


async def generated_paths(video_path: str) -> list[str]:
    """Files Parlarr wrote for this video: never mistaken for sidecar subtitles."""
    async with session_scope() as session:
        rows = await session.scalars(
            sa.select(GeneratedFile.path).where(GeneratedFile.video_path == video_path)
        )
        return list(rows)


# --- output pre-flight (01-architecture.md section 5) ---


async def job_targets(
    payload: payloads.GeneratePayload,
    video: Path,
    language: Language,
    snapshot: PipelineSnapshot,
    session: AsyncSession,
) -> tuple[LayoutMode, dict[str, Path]]:
    """The layout (request, title override, style) and the files a generate job writes."""
    overrides = await title_overrides(str(video), session)
    layout = payload.layout or overrides.layout_override or snapshot.output_style.layout
    layouts: list[Literal["inline", "column"]] = (
        ["inline", "column"] if layout == "both" else [layout]
    )
    mm, native = snapshot.media_management, snapshot.languages.native_language
    return layout, target_paths(video, language, layouts, mm, native)


async def output_refusal(payload: payloads.GeneratePayload) -> str | None:
    """Why a generate job for ``payload`` would stop at its pre-flight (a file it would write is
    the user's, was edited, or is Parlarr's own and may not be replaced), so callers report it
    as skipped instead of queueing it. None when the job may run, and when the language is only
    known once the file is probed: the job's own pre-flight in ``select`` checks it then."""
    snapshot = live_snapshot()
    roots = snapshot.media_management.library_roots
    try:
        video = await asyncio.to_thread(resolve_within, payload.video_path, roots)
    except PathNotAllowedError:
        return None  # the job fails with path_not_allowed
    async with session_scope() as session:
        code = payload.language or (await title_overrides(str(video), session)).language_override
        language = get_language(code or "")
        if language is None:
            return None
        try:
            _, targets = await job_targets(payload, video, language, snapshot, session)
            await check_targets(
                targets.values(),
                explicit=payload.regenerate or payload.from_cue_set_id is not None,
                mm=snapshot.media_management,
                session=session,
            )
        except ParlarrError as exc:
            return str(exc)
    return None


async def save_probe(result: ProbeResult) -> None:
    """Upsert the probe row in one statement: a probe job and a request can store the same file
    at once (issue #160). The gate verdicts stay while the size and mtime are unchanged and are
    dropped otherwise (the file changed)."""
    async with session_scope() as session:
        insert = dialect_insert(session, ProbeResultRow).values(
            video_path=result.video_path,
            size=result.size,
            mtime_ns=result.mtime_ns,
            duration_ms=result.duration_ms,
            data=result.model_dump(mode="json"),
            verdicts={},
            probed_at=payloads.now(),
        )
        new = insert.excluded
        same_file = sa.and_(
            ProbeResultRow.size == new.size, ProbeResultRow.mtime_ns == new.mtime_ns
        )
        set_: dict[str, sa.ColumnElement[Any]] = {
            name: new[name] for name in ("size", "mtime_ns", "duration_ms", "data", "probed_at")
        }
        set_["verdicts"] = sa.case((same_file, ProbeResultRow.verdicts), else_=new.verdicts)
        await session.execute(
            insert.on_conflict_do_update(index_elements=[ProbeResultRow.video_path], set_=set_)
        )


async def save_verdicts(video_path: str, language: str, verdicts: Sequence[TrackVerdict]) -> None:
    """Store the language's verdicts. A provisional verdict (a preview or probe job judges
    embedded tracks on metadata) never replaces a final one a job stored for the same embedded
    track (issue #175); a sidecar is keyed by its path, which a new download may reuse, so its
    latest verdict always wins. A verdict without a cue count keeps the stored count: the
    verdicts are dropped when the file changes (``save_probe``), and estimates use the count."""
    async with session_scope() as session:
        # Write-lock the row before reading it (SQLite: the database write lock; PostgreSQL:
        # the row lock), so a probe job and a request saving other languages at once cannot
        # both read the old verdicts and each drop the other's (issue #160).
        await session.execute(
            sa.update(ProbeResultRow)
            .where(ProbeResultRow.video_path == video_path)
            .values(video_path=ProbeResultRow.video_path)
            .execution_options(synchronize_session=False)
        )
        row = await session.get(ProbeResultRow, video_path)
        if row is not None:
            try:
                stored = [TrackVerdict.model_validate(v) for v in row.verdicts.get(language, [])]
            except ValidationError:  # stored by an older version: no count to keep
                stored = []
            by_key = {v.ref.key(): v for v in stored}
            kept = []
            for v in verdicts:
                old = by_key.get(v.ref.key())
                # A sidecar is keyed by its path alone, and Bazarr may replace it there with a file
                # the stored final verdict never saw: only an embedded track keeps its verdict.
                if (
                    old is not None
                    and v.provisional
                    and not old.provisional
                    and old.ref.origin == "embedded"
                ):
                    v = old
                elif old is not None and v.cue_count is None and old.cue_count is not None:
                    v = v.model_copy(update={"cue_count": old.cue_count})
                kept.append(v)
            row.verdicts = {**row.verdicts, language: [v.model_dump(mode="json") for v in kept]}


async def probe_video(video: Path, *, timeout: float = 60) -> ProbeResult:
    """ffprobe + sidecars (excluding Parlarr's own outputs), stored in ``probe_results``."""
    result = await probing.probe(
        video, sidecar_exclude=await generated_paths(str(video)), timeout=timeout
    )
    await save_probe(result)
    return result


async def cached_probe(video: Path, *, refresh: bool = False) -> ProbeResult:
    """The stored probe unless the file's size or mtime changed (or ``refresh``), with the
    sidecar subtitles a directory listing finds now: a subtitle written next to the video
    later (Bazarr puts its downloads there) changes neither its size nor its mtime."""
    if not refresh:
        try:
            stat = await asyncio.to_thread(video.stat)
        except OSError:
            stat = None
        async with session_scope() as session:
            row = await session.get(ProbeResultRow, str(video))
        if (
            stat is not None
            and row is not None
            and (row.size, row.mtime_ns)
            == (
                stat.st_size,
                stat.st_mtime_ns,
            )
        ):
            cached = ProbeResult.model_validate(row.data)
            exclude = await generated_paths(str(video))
            with contextlib.suppress(OSError):  # gone since the stat: probe_video reports it
                sidecars = await asyncio.to_thread(discover_sidecars, video, exclude=exclude)
                if sidecars != cached.sidecars:
                    cached = cached.model_copy(update={"sidecars": sidecars})
                    await save_probe(cached)  # same size and mtime: the stored verdicts stay
                return cached
    return await probe_video(video)


# --- the plan ---


def transcription_configured(settings: TranscriptionSettings) -> bool:
    if settings.backend == "remote":
        return bool(settings.remote.base_url.strip())
    return settings.backend == "local"


type TrackCues = tuple[dict[str, list[SourceCue]], dict[str, str]]


async def read_track_cues(
    probe: ProbeResult,
    work_dir: Path,
    *,
    checkpoint: Callable[[], Awaitable[None]] | None = None,
    limiter: Callable[[], AbstractAsyncContextManager[None]] | None = None,
    embedded: bool = True,
) -> TrackCues:
    """Cues of every text track and text sidecar (the gate compares cue counts across tracks),
    plus the errors of tracks that could not be read. ``checkpoint`` runs before each track and
    ``limiter`` (the ffmpeg slot) is held around each read only. ``embedded`` False reads the
    sidecars only: cheap (no ffmpeg) and ``work_dir`` is then unused (previews, probe jobs)."""
    cues: dict[str, list[SourceCue]] = {}
    errors: dict[str, str] = {}
    refs = [
        TrackRef(origin="embedded", stream_index=t.index)
        for t in probe.tracks
        if t.is_text and embedded
    ]
    refs += [TrackRef(origin="sidecar", path=s.path) for s in probe.sidecars if s.is_text]
    for ref in refs:
        if checkpoint is not None:
            await checkpoint()
        try:
            async with limiter() if limiter is not None else contextlib.nullcontext():
                cues[ref.key()] = await read.read_cues(ref, probe, work_dir)
        except SourceError as exc:
            errors[ref.key()] = str(exc)
    return cues, errors


async def sidecar_cues(probe: ProbeResult) -> TrackCues:
    """The text sidecars' cues for gates without a job (previews, probe jobs): reading a file is
    cheap, extracting an embedded track is not, so embedded verdicts stay provisional."""
    return await read_track_cues(probe, Path(probe.video_path).parent, embedded=False)


async def ocr_available(language: str, snapshot: PipelineSnapshot) -> bool:
    installed = await ocr.tesseract_languages()
    return installed is not None and ocr.traineddata(language, snapshot.sources.ocr) in installed


def evaluate(
    probe: ProbeResult,
    language: str,
    snapshot: PipelineSnapshot,
    cues: Mapping[str, Sequence[SourceCue]] | None,
    errors: Mapping[str, str] | None,
    *,
    ocr_ok: bool,
) -> list[TrackVerdict]:
    verdicts = gate.evaluate(
        probe,
        language,
        cues,
        snapshot.sources.quality_gate,
        bilingual_split=snapshot.sources.bilingual_split,
        ocr_available=ocr_ok,
        read_errors=errors,
    )
    return _mark_provisional(probe, verdicts, {*(cues or {}), *(errors or {})})


def _mark_provisional(
    probe: ProbeResult, verdicts: list[TrackVerdict], read: set[str]
) -> list[TrackVerdict]:
    """``provisional`` on every text verdict whose cue checks were not applied in full: its own
    cues were not read, or another unread non-forced text track (a cue-ratio reference) has no
    known cue count. Jobs judge image tracks the same way (no cues), so those never are."""
    text = [v.ref.key() for v in verdicts if _is_text(probe, v.ref)]
    unknown = {
        v.ref.key()
        for v in verdicts
        if v.ref.key() in text
        and v.ref.key() not in read
        and v.cue_count is None
        and not _forced(probe, v.ref)
    }
    marked = {key for key in text if key not in read or unknown - {key}}
    return [v.model_copy(update={"provisional": v.ref.key() in marked}) for v in verdicts]


def _forced(probe: ProbeResult, ref: TrackRef) -> bool:
    if ref.origin == "embedded":
        return any(t.index == ref.stream_index and t.forced for t in probe.tracks)
    return any(s.path == ref.path and s.forced for s in probe.sidecars)


def _track_language(probe: ProbeResult, ref: TrackRef) -> str | None:
    if ref.origin == "embedded":
        return next((t.language for t in probe.tracks if t.index == ref.stream_index), None)
    return next((s.language for s in probe.sidecars if s.path == ref.path), None)


def _rejections(verdicts: Sequence[TrackVerdict]) -> str:
    parts = [
        f"{v.label}: " + ", ".join(r.message for r in v.reasons if r.code not in _INFORMATIONAL)
        for v in verdicts
    ]
    return f" ({'; '.join(parts)})" if parts else ""


def best_text(verdicts: Sequence[TrackVerdict], origins: set[str]) -> TrackVerdict | None:
    """The accepted text track to use: non-SDH first, then the most cues."""
    accepted = [v for v in verdicts if v.accepted and v.ref.origin in origins]
    accepted.sort(
        key=lambda v: (
            any(r.code is VerdictCode.HEARING_IMPAIRED for r in v.reasons),
            -(v.cue_count or 0),
        )
    )
    return accepted[0] if accepted else None


def coverage_reference(
    probe: ProbeResult,
    verdicts: Sequence[TrackVerdict],
    cues: Mapping[str, Sequence[SourceCue]],
    language: str,
    junk_patterns: Sequence[str],
) -> tuple[str, list[PreparedCue]] | None:
    """The text track a Whisper transcript is checked against (issue #38) as (label, dialogue
    cues), or None when no track read has dialogue left. Only cue times are compared, so any
    language will do. Ranked: not partial (forced, or a title keyword the gate flagged), then in
    ``language``, then the most cues left by ``clean_cues`` with the default rules, whatever the
    user's own settings keep: sound tags, lyrics and credits are not speech Whisper must hear."""
    best: tuple[tuple[bool, bool, int], str, list[PreparedCue]] | None = None
    for verdict in verdicts:  # an image or unread track has no cues
        track = cues.get(verdict.ref.key(), ())
        prepared = [PreparedCue.model_validate(cue.model_dump()) for cue in track]
        dialogue = clean_cues(prepared, CleaningConfig(), junk_patterns)
        if not dialogue:
            continue
        partial = _forced(probe, verdict.ref) or any(
            r.code is VerdictCode.TITLE_KEYWORD for r in verdict.reasons
        )
        rank = (partial, _track_language(probe, verdict.ref) != language, -len(dialogue))
        if best is None or rank < best[0]:
            best = (rank, verdict.label, dialogue)
    return None if best is None else (best[1], best[2])


def _audio_stream(probe: ProbeResult, language: str) -> int | None:
    audio = [t for t in probe.tracks if t.kind is TrackKind.AUDIO]
    for track in (
        next((t for t in audio if t.language == language), None),
        next((t for t in audio if t.default), None),
        audio[0] if audio else None,
    ):
        if track is not None:
            return track.index
    return None


async def build_plan(
    probe: ProbeResult,
    language: Language,
    priority: Sequence[SourcePriorityItem],
    snapshot: PipelineSnapshot,
    *,
    transcription_ok: bool,
    bazarr: BazarrLookup | None,
    force_kind: SourceKind | None,
    force_track: TrackRef | None,
    track_cues: TrackCues | None,
    work_dir: Path | None,
    ocr_ok: bool | None = None,
    transcription_failure: str | None = None,
) -> SourcePlan:
    """Walk the priority list: the first available kind is the primary, later available kinds
    are fallbacks (display only), the rest are skipped with their reason. ``track_cues`` (from
    ``read_track_cues``) None gives a metadata-only gate (previews); ``work_dir`` is where a
    Bazarr download goes (the job's ``tracks/`` folder). Raises ``source_unavailable`` listing
    every kind's reason when nothing is available. ``ocr_ok`` None asks tesseract; estimates
    pass the answer they asked for once. ``transcription_failure`` is why transcription failed
    during the job (D-A9 fallback): transcription then counts as unavailable for that reason."""
    transcription_ok = transcription_ok and transcription_failure is None
    enabled = {item.kind for item in priority if item.enabled}
    ocr_ok = SourceKind.OCR in enabled and (
        await ocr_available(language.code, snapshot) if ocr_ok is None else ocr_ok
    )
    cues, errors = track_cues if track_cues is not None else (None, {})
    verdicts = evaluate(probe, language.code, snapshot, cues, errors, ocr_ok=ocr_ok)
    name = language.name

    if force_track is not None and force_kind is None:
        image = any(
            v.ref.key() == force_track.key() and v.usable_as == "ocr" for v in verdicts
        ) or any(
            t.index == force_track.stream_index and t.is_image
            for t in probe.tracks
            if force_track.origin == "embedded"
        )
        force_kind = SourceKind.OCR if image else SourceKind(force_track.origin)

    reference: SourceChoice | None = None

    async def available(kind: SourceKind) -> SourceChoice | str:
        nonlocal reference
        if kind is SourceKind.HYBRID:
            if not transcription_ok:
                return whisper_reason()
            # The reference is the first enabled text kind, in list order, with an accepted
            # track; a disabled kind is never a reference (01-architecture.md section 4.4), but
            # it is named, so the reason always says whether Bazarr was asked.
            reasons = []
            for item in priority:
                if item.kind not in _TEXT_KINDS:
                    continue
                if not item.enabled:
                    reasons.append(f"{item.kind}: disabled")
                    continue
                choice = await available(item.kind)
                if isinstance(choice, SourceChoice):
                    reference = choice
                    return SourceChoice(kind=kind, ref=None, label=f"Whisper + {choice.label}")
                reasons.append(f"{item.kind}: {choice}")
            detail = f" ({'; '.join(reasons)})" if reasons else ""
            return f"no enabled text subtitle source has an accepted {name} track{detail}"
        if kind in (SourceKind.EMBEDDED, SourceKind.SIDECAR):
            if force_track is not None:
                forced = next((v for v in verdicts if v.ref.key() == force_track.key()), None)
                if (
                    forced is None
                    or forced.ref.origin != kind.value
                    or not _is_text(probe, forced.ref)
                ):
                    return f"the requested track is not a {kind} text track"
                return SourceChoice(kind=kind, ref=forced.ref, label=forced.label)
            best = best_text(verdicts, {kind.value})
            if best is not None:
                return SourceChoice(kind=kind, ref=best.ref, label=best.label)
            # Image tracks in the language are named too: their reason says they need OCR.
            rejected = [
                v
                for v in verdicts
                if v.ref.origin == kind.value
                and _track_language(probe, v.ref) in (language.code, None)
            ]
            return f"no accepted {kind} {name} text track{_rejections(rejected)}"
        if kind is SourceKind.BAZARR:
            if bazarr is None:
                return "no Bazarr connection is configured"
            # Once a primary is chosen Bazarr is only listed (a fallback): no search, no wait.
            ref = await bazarr.find(probe, language.code, work_dir, search=primary is None)
            if ref is None:
                return f"Bazarr has no {name} subtitle for this file"
            return SourceChoice(kind=kind, ref=ref, label=f"Bazarr · {Path(ref.path or '').name}")
        if kind is SourceKind.WHISPER:
            if transcription_ok:
                return SourceChoice(kind=kind, ref=None, label="Whisper transcription")
            return whisper_reason()
        # OCR
        images = [v for v in verdicts if v.usable_as == "ocr"]
        if force_track is not None:
            images = [v for v in images if v.ref.key() == force_track.key()]
        if images:
            return SourceChoice(kind=kind, ref=images[0].ref, label=images[0].label)
        if not ocr_ok:
            return f"OCR needs tesseract with {name} language data"
        return f"no {name} image subtitle track"

    def whisper_reason() -> str:
        if transcription_failure is not None:
            return transcription_failure
        if not transcription_configured(snapshot.transcription):
            return "transcription is not configured"
        return "the transcription server check failed"

    primary: SourceChoice | None = None
    primary_reference: SourceChoice | None = None
    fallbacks: list[SourceChoice] = []
    skipped: list[SkippedSource] = []
    for item in priority:
        if force_kind is not None and item.kind is not force_kind:
            continue
        if not item.enabled:
            skipped.append(SkippedSource(kind=item.kind, reason="disabled"))
            continue
        choice = await available(item.kind)
        if isinstance(choice, str):
            skipped.append(SkippedSource(kind=item.kind, reason=choice))
        elif primary is None:
            primary = choice
            primary_reference = reference if choice.kind is SourceKind.HYBRID else None
        else:
            fallbacks.append(choice)
    if primary is None:
        reasons = "; ".join(f"{s.kind}: {s.reason}" for s in skipped) or "no source is enabled"
        raise ParlarrError(f"no usable {name} source: {reasons}", code="source_unavailable")

    native_ref: TrackRef | None = None
    native = get_language(snapshot.languages.native_language)
    if snapshot.translation.reference_mode and native is not None and native != language:
        native_verdicts = evaluate(probe, native.code, snapshot, cues, errors, ocr_ok=False)
        origins = {k.value for k in enabled & {SourceKind.EMBEDDED, SourceKind.SIDECAR}}
        best = best_text(native_verdicts, origins)
        native_ref = best.ref if best else None

    return SourcePlan(
        language=language.code,
        primary=primary,
        reference=primary_reference,
        native_reference=native_ref,
        audio_stream_index=_audio_stream(probe, language.code),
        fallbacks=fallbacks,
        skipped=skipped,
        verdicts=verdicts,
    )


def _is_text(probe: ProbeResult, ref: TrackRef) -> bool:
    if ref.origin == "embedded":
        return any(t.index == ref.stream_index and t.is_text for t in probe.tracks)
    if ref.origin == "sidecar":
        return any(s.path == ref.path and s.is_text for s in probe.sidecars)
    return True


async def preview_plan(
    video_path: str, language: str | None, session: AsyncSession, *, refresh: bool = False
) -> tuple[ProbeResult, list[TrackVerdict], SourcePlan | None]:
    """Probe (cached in probe_results unless size/mtime changed), gate, plan; used by GET /probe
    and title detail. The gate reads the text sidecars (``sidecar_cues``); embedded text tracks
    are judged on metadata and marked provisional. Transcription counts as available when it
    is configured (no request is made)."""
    # Both modules import this one.
    from parlarr.pipeline.language import resolve_language
    from parlarr.pipeline.stages.select import bazarr_lookup as bazarr_connections

    snapshot = live_snapshot()
    result = await cached_probe(Path(video_path), refresh=refresh)
    payload = payloads.GeneratePayload(video_path=video_path, language=language)
    try:
        lang = await resolve_language(payload, result, snapshot.languages, session)
    except ParlarrError:
        return result, [], None
    priority = await effective_priority(video_path, session, snapshot.sources.priority)
    cues = await sidecar_cues(result)
    try:
        plan: SourcePlan | None = await build_plan(
            result,
            lang,
            priority,
            snapshot,
            transcription_ok=transcription_configured(snapshot.transcription),
            bazarr=await bazarr_connections(),  # work_dir None: lists only, never searches
            force_kind=None,
            force_track=None,
            track_cues=cues,
            work_dir=None,
        )
    except ParlarrError:
        plan = None
    verdicts = plan.verdicts if plan else evaluate(result, lang.code, snapshot, *cues, ocr_ok=False)
    await save_verdicts(result.video_path, lang.code, verdicts)
    return result, verdicts, plan

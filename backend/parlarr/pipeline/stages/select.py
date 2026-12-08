"""Stage 2 ``select``: resolve the language, run the track-quality gate on every text track and
build the source plan (01-architecture.md section 4.4)."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, ClassVar

from parlarr.db.session import session_scope
from parlarr.integrations.bazarr import BazarrLookupImpl
from parlarr.jobs.maintenance import model_check
from parlarr.jobs.payloads import Resource
from parlarr.pipeline import select as selection
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.language import resolve_language
from parlarr.pipeline.models import SourcePlan
from parlarr.pipeline.outputs import check_targets, check_writable
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.models import ProbeResult, TrackRef


class ConnectedBazarr:
    """``pipeline.select.BazarrLookup`` over the enabled Bazarr connections: the first subtitle
    Bazarr has (or finds, when the job may search) for the file. The reference points at the
    subtitle next to the video; ``acquire`` copies it into the job's work folder before reading
    it. Only a job (``work_dir`` set) asking for Bazarr as its primary or Hybrid reference
    (``search``) triggers a search; previews and display-only fallbacks only list. One instance
    (one job) searches a language at most once, even when the plan is built twice.
    ``checkpoint`` runs between the polls that wait for a search to finish."""

    def __init__(self, checkpoint: Callable[[], Awaitable[None]] | None = None) -> None:
        self.impl = BazarrLookupImpl()
        self.checkpoint = checkpoint
        self.searched: set[tuple[str, str]] = set()

    async def find(
        self, probe: ProbeResult, language: str, work_dir: Path | None, *, search: bool
    ) -> TrackRef | None:
        key = (probe.video_path, language)
        search = search and work_dir is not None and key not in self.searched
        if search:
            self.searched.add(key)
        paths = await self.impl.subtitles_for(
            probe.video_path, language, search=search, checkpoint=self.checkpoint
        )
        return TrackRef(origin="bazarr", path=paths[0]) if paths else None


async def bazarr_lookup(
    checkpoint: Callable[[], Awaitable[None]] | None = None,
) -> selection.BazarrLookup | None:
    """A registered override (tests), else the connections when one is enabled, else None
    (the plan then says that no Bazarr connection is configured)."""
    override = selection.bazarr_lookup()
    if override is not None:
        return override
    lookup = ConnectedBazarr(checkpoint)
    return lookup if await lookup.impl.configured() else None


class SelectStage:
    id: ClassVar[StageId] = StageId.SELECT
    artefacts: ClassVar[tuple[str, ...]] = ("plan.json",)

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        probe = ctx.work.read_model("probe.json", ProbeResult)
        snapshot = ctx.snapshot
        async with session_scope() as session:
            language = await resolve_language(ctx.payload, probe, snapshot.languages, session)
            # Pre-flight: a folder or a file this job could not write stops it here, before any
            # transcription or LLM spend (the write stage repeats the checks).
            await asyncio.to_thread(check_writable, ctx.video.parent)
            _, targets = await selection.job_targets(
                ctx.payload, ctx.video, language, snapshot, session
            )
            await check_targets(
                targets.values(),
                explicit=ctx.payload.regenerate,
                mm=snapshot.media_management,
                session=session,
            )
            priority = await selection.effective_priority(
                str(ctx.video), session, snapshot.sources.priority
            )
        ctx.progress(0.2, "checking subtitle tracks")
        # Each track is read with its own ffmpeg slot and a checkpoint before it; the plan logic
        # (tesseract query, Bazarr search and download) runs without holding the slot, and the
        # cues are read once even when the plan is rebuilt without transcription.
        tracks = ctx.work.root / "tracks"
        tracks.mkdir(parents=True, exist_ok=True)
        track_cues = await selection.read_track_cues(
            probe, tracks, checkpoint=ctx.checkpoint, limiter=lambda: ctx.resource(Resource.FFMPEG)
        )

        bazarr = await bazarr_lookup(ctx.checkpoint)

        async def plan(transcription_ok: bool) -> SourcePlan:
            await ctx.checkpoint()
            return await selection.build_plan(
                probe,
                language,
                priority,
                snapshot,
                transcription_ok=transcription_ok,
                bazarr=bazarr,
                force_kind=ctx.payload.source,
                force_track=ctx.payload.track,
                track_cues=track_cues,
                work_dir=tracks,
                transcription_failure=ctx.transcription_failure,
            )

        # Transcription is checked (one request) only when the plan would actually use it.
        result = await plan(selection.transcription_configured(snapshot.transcription))
        if result.primary.kind in (SourceKind.WHISPER, SourceKind.HYBRID):
            transcriber = await ctx.transcriber()
            await ctx.checkpoint()
            check = await transcriber.check() if transcriber is not None else None
            if check is None or not check.ok:
                ctx.warn("transcription_unavailable", check.message if check else "not configured")
                result = await plan(False)
        # A model the daily check found missing pauses the job here, before any spend (#11).
        await model_check.ensure_available(
            snapshot.translation, hybrid=result.primary.kind is SourceKind.HYBRID
        )
        # After the model check, so a job that pauses there and resumes warns once. Only when the
        # priority list chose the source: a forced source is the owner's choice (forced Hybrid
        # fails with the reason instead).
        kinds = [item.kind for item in priority if item.enabled]
        if (
            ctx.payload.source is None
            and result.primary.kind is SourceKind.WHISPER
            and SourceKind.HYBRID in kinds
            and kinds.index(SourceKind.HYBRID) < kinds.index(SourceKind.WHISPER)
        ):
            reason = next(s.reason for s in result.skipped if s.kind is SourceKind.HYBRID)
            ctx.warn(
                "hybrid_skipped", f"Hybrid was not used, so this job uses Whisper alone: {reason}"
            )
        await selection.save_verdicts(probe.video_path, language.code, result.verdicts)
        # A Whisper transcript is checked against a text track's cue times (issue #38).
        reference = None
        if result.primary.kind is SourceKind.WHISPER:
            reference = await asyncio.to_thread(  # cleans every text track: off the loop
                selection.coverage_reference,
                probe,
                result.verdicts,
                track_cues[0],
                language.code,
                snapshot.processing.hallucination.junk_patterns,
            )
        if reference is None:  # a re-run (transcription fallback) leaves no stale file
            ctx.work.path("coverage_reference.json").unlink(missing_ok=True)
        else:
            ctx.work.write_json("coverage_reference.json", reference[1])
        ctx.work.write_json("plan.json", result)
        ctx.plan, ctx.language = result, language
        return {
            "language": language.code,
            "source": result.primary.kind,
            "label": result.primary.label,
            "skipped": [s.model_dump(mode="json") for s in result.skipped],
            "coverageReference": reference[0] if reference else None,
        }

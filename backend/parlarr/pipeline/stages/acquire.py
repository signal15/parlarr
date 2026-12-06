"""Stage 4 ``acquire``: read the primary text source (embedded, sidecar, Bazarr download or
OCR) or the hybrid subtitle reference and, in reference mode, the native-language reference
track. The source chosen by ``select`` is used or the stage fails; it never falls back to
another source (D-A9)."""

import asyncio
from pathlib import Path
from typing import Any, ClassVar

from parlarr.core.models import SourceCue
from parlarr.core.paths import PathNotAllowedError, resolve_within
from parlarr.integrations.bazarr import copy_into
from parlarr.jobs.payloads import Resource
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.bilingual import split_bilingual
from parlarr.sources.models import ProbeResult, SourceError, TrackRef
from parlarr.sources.ocr import ocr_track
from parlarr.sources.read import MAX_SUBTITLE_BYTES, read_cues

_PRIMARY = {SourceKind.EMBEDDED, SourceKind.SIDECAR, SourceKind.BAZARR, SourceKind.OCR}


def _fetch(path: str, tracks: Path, roots: list[str]) -> Path:
    if Path(path).resolve().is_relative_to(tracks.resolve()):
        return Path(path)
    try:
        source = resolve_within(path, roots)
        # Bazarr is semi-trusted: refuse an oversized file before copying it (SEC-37).
        if source.stat().st_size > MAX_SUBTITLE_BYTES:
            raise SourceError("unreadable", f"{source.name} is larger than a subtitle file can be")
        tracks.mkdir(parents=True, exist_ok=True)
        return copy_into(str(source), tracks)
    except PathNotAllowedError:
        raise SourceError("unreadable", f"{Path(path).name} is outside the library roots") from None
    except OSError as exc:
        raise SourceError("file_missing", f"{Path(path).name}: {exc.strerror}") from None


class AcquireStage:
    id: ClassVar[StageId] = StageId.ACQUIRE
    artefacts: ClassVar[tuple[str, ...]] = ()  # listed per job in the stage summary

    def applies(self, ctx: StageContext) -> bool:
        plan = ctx.plan
        return plan is not None and (
            plan.primary.kind in _PRIMARY
            or plan.reference is not None
            or plan.native_reference is not None
        )

    async def _fetch_bazarr(self, ctx: StageContext, ref: TrackRef) -> TrackRef:
        """Copy the subtitle Bazarr reported (next to the video, inside the library roots) into
        the job's ``tracks/`` folder, where ``read_cues`` accepts a Bazarr file. A reference
        that already points into the folder is used as it is."""
        if ref.path is None:
            return ref
        copied = await asyncio.to_thread(
            _fetch, ref.path, ctx.work.root / "tracks", ctx.snapshot.media_management.library_roots
        )
        return ref.model_copy(update={"path": str(copied)})

    async def _text(self, ctx: StageContext, ref: TrackRef, probe: ProbeResult) -> list[SourceCue]:
        async with ctx.resource(Resource.FFMPEG):
            return await read_cues(ref, probe, ctx.work.root / "tracks")

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        plan, language = ctx.need_plan(), ctx.need_language()
        probe = ctx.work.read_model("probe.json", ProbeResult)
        written: list[str] = []
        summary: dict[str, Any] = {}
        # The hybrid reference (a text track) goes to source_cues.json like a primary source.
        source = plan.primary if plan.primary.kind in _PRIMARY else plan.reference
        ref = source.ref if source is not None else None
        if source is not None and ref is not None:
            ctx.progress(0.0, f"reading {source.label}")
            if source.kind is SourceKind.OCR:
                async with ctx.resource(Resource.FFMPEG):
                    cues = await ocr_track(
                        ref,
                        probe,
                        language.code,
                        ctx.work.root / "ocr",
                        ctx.snapshot.sources.ocr,
                        progress=lambda fraction, message: ctx.progress(fraction, message),
                        checkpoint=ctx.checkpoint,
                    )
            else:
                if source.kind is SourceKind.BAZARR:
                    ref = await self._fetch_bazarr(ctx, ref)
                cues = await self._text(ctx, ref, probe)
                verdict = next((v for v in plan.verdicts if v.ref.key() == ref.key()), None)
                if (
                    verdict is not None
                    and verdict.bilingual
                    and ctx.snapshot.sources.bilingual_split
                ):
                    cues = split_bilingual(cues, language.code) or cues
            if not cues:
                raise SourceError("unreadable", f"{source.label} has no {language.name} cues")
            ctx.work.write_json("source_cues.json", cues)
            written.append("source_cues.json")
            summary["cues"] = len(cues)
        if plan.native_reference is not None:
            await ctx.checkpoint()
            reference = await self._text(ctx, plan.native_reference, probe)
            ctx.work.write_json("native_reference.json", reference)
            written.append("native_reference.json")
            summary["referenceCues"] = len(reference)
        return summary | {"artefacts": written}

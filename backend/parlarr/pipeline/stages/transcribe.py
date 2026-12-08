"""Stage 3 ``transcribe``: extract audio, transcribe chunk by chunk (one batch per chunk) and
stitch the chunks (02-contracts.md section 3). The hallucination filter is applied to every
chunk through the transcriber's segment filter (lesson 5)."""

import asyncio
from collections.abc import Sequence
from typing import Any, ClassVar

from parlarr.core.errors import ParlarrError
from parlarr.core.models import SourceCue, Transcript
from parlarr.jobs.payloads import Resource, StageStatus
from parlarr.pipeline.align import align, unheard_runs
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.models import ProbeResult, TrackKind
from parlarr.transcribe import (
    BYTES_PER_SECOND,
    AudioInput,
    ChunkSpec,
    TranscriptionError,
    extract_audio,
    plan_chunks,
    stitch,
)
from parlarr.translate.base import TokenUsage

# transcript_gaps reports a run of unheard reference cues (issue #38) of at least GAP_CUES cues
# spanning at least GAP_MS from its first start to its latest end, and names at most GAP_RANGES.
GAP_CUES = 3
GAP_MS = 10_000
GAP_RANGES = 10


class TranscribeStage:
    id: ClassVar[StageId] = StageId.TRANSCRIBE
    artefacts: ClassVar[tuple[str, ...]] = ("transcript.json",)

    def applies(self, ctx: StageContext) -> bool:
        plan = ctx.plan
        return plan is not None and plan.primary.kind in (SourceKind.WHISPER, SourceKind.HYBRID)

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        transcriber = await ctx.transcriber()
        plan, language = ctx.plan, ctx.language
        if transcriber is None or plan is None or language is None:
            raise TranscriptionError("transcription is not configured")
        probe = ctx.work.read_model("probe.json", ProbeResult)
        if not probe.duration_ms:
            raise ParlarrError("the file reports no duration", code="unreadable")
        remote = ctx.snapshot.transcription.remote
        shared = ctx.snapshot.transcription.backend == "remote" and remote.shared_path
        max_bytes = transcriber.max_chunk_bytes
        if shared and not _server_picks(probe, plan.audio_stream_index):
            # Issue #172: upload the chosen stream instead, in chunks sized for an upload.
            shared, max_bytes = False, remote.max_upload_mb * 1_000_000
            ctx.warn(
                "shared_path_stream_fallback",
                f"audio stream #{plan.audio_stream_index} is not the file's first and default "
                "audio stream, which a server reading the shared file would transcribe; "
                "uploading the extracted stream instead",
            )
        fmt = remote.upload_format
        overlap_ms = remote.chunk_overlap_s * 1000
        chunks = plan_chunks(
            probe.duration_ms,
            bytes_per_second=BYTES_PER_SECOND[fmt],
            max_bytes=max_bytes,
            overlap_ms=overlap_ms,
        )
        batches = await ctx.job.plan_batches(
            self.id, [(chunk.start_ms, chunk.end_ms) for chunk in chunks]
        )
        parts: list[tuple[ChunkSpec, Transcript]] = []
        total = len(batches)
        for batch in batches:
            spec = ChunkSpec(batch.batch_index, batch.first_item, batch.last_item)
            name = f"transcript/chunk_{spec.index:03d}.json"
            if batch.status is StageStatus.COMPLETED and ctx.work.valid_model(name, Transcript):
                parts.append((spec, ctx.work.read_model(name, Transcript)))
                continue
            await ctx.checkpoint()
            await ctx.job.set_batch(self.id, spec.index, StageStatus.RUNNING)
            audio = None
            if not shared:
                audio = ctx.work.path(f"audio/chunk_{spec.index:03d}.{fmt}")
                async with ctx.resource(Resource.FFMPEG):
                    await extract_audio(
                        ctx.video,
                        audio,
                        stream_index=plan.audio_stream_index,
                        fmt=fmt,
                        start_ms=spec.start_ms,
                        end_ms=spec.end_ms,
                    )
            done = len(parts)

            def progress(fraction: float, message: str, done: int = done) -> None:
                overall = (done + fraction) / total
                ctx.progress(overall, f"transcribing {overall:.0%}", done=done, total=total)

            await ctx.checkpoint()
            async with ctx.resource(Resource.TRANSCRIPTION):
                result = await transcriber.transcribe(
                    AudioInput(audio, ctx.video, spec.start_ms, spec.end_ms),
                    language=language.code,
                    progress=progress,
                    checkpoint=ctx.checkpoint,
                )
            ctx.work.write_json(name, result.transcript)  # before the batch is marked done
            if not result.transcript.segments:
                # Usually a hallucinated line repeated through the chunk and filtered out
                # (issue #15). Cached chunks were warned about in the run that wrote them.
                ctx.warn(
                    "transcript_chunk_empty",
                    f"no text kept from {clock(spec.start_ms)} to {clock(spec.end_ms)}: the "
                    "transcription of this part was empty or held only text that the "
                    "hallucination filter removed",
                )
            await ctx.record_usage(
                "transcription",
                transcriber.name,
                result.model,
                TokenUsage(),
                audio_ms=result.audio_ms,
            )
            await ctx.job.set_batch(self.id, spec.index, StageStatus.COMPLETED)
            parts.append((spec, result.transcript))
        transcript = stitch(parts, overlap_ms=overlap_ms)
        ctx.work.write_json("transcript.json", transcript)
        data: dict[str, Any] = {"chunks": total, "segments": len(transcript.segments)}
        if plan.primary.kind is SourceKind.WHISPER:
            data |= await _check_coverage(ctx, transcript)
        return data


async def _check_coverage(ctx: StageContext, transcript: Transcript) -> dict[str, Any]:
    """Compare the transcript with the coverage reference that select wrote (issue #38): warn
    about long stretches where the subtitle track has lines and no word was transcribed.
    Without a valid reference holding cues there is no check and no data."""
    name = "coverage_reference.json"
    reference = ctx.work.read_list(name, PreparedCue) if ctx.work.valid(name) else []
    if not reference:
        return {}
    # The alignment window fuse uses; CPU-bound on large inputs, so off the event loop.
    aligned, _ = await asyncio.to_thread(
        align, transcript, reference, max_offset_ms=ctx.snapshot.sources.hybrid.max_offset_ms
    )
    gaps = [
        run
        for run in unheard_runs(aligned)
        if len(run) >= GAP_CUES and max(c.end_ms for c in run) - run[0].start_ms >= GAP_MS
    ]
    if gaps:
        label = ctx.results.get(StageId.SELECT, {}).get("coverageReference")
        ctx.warn("transcript_gaps", gaps_message(gaps, label or "the subtitle track"))
    unheard = sum(1 for a in aligned if not a.words)
    return {"coverage": round(1 - unheard / len(aligned), 3), "unheardCues": unheard}


def gaps_message(gaps: Sequence[Sequence[SourceCue]], label: str) -> str:
    ranges = [f"{clock(run[0].start_ms)} to {clock(max(c.end_ms for c in run))}" for run in gaps]
    more = len(ranges) - GAP_RANGES
    shown = ", ".join(ranges[:GAP_RANGES]) + (f", and {more} more" if more > 0 else "")
    count = f"{len(gaps)} stretch" + ("es" if len(gaps) > 1 else "")
    return f"no words transcribed in {count} where {label} has lines: {shown}"


def clock(ms: int) -> str:
    """mm:ss, the time format of every stage warning that names a stretch of the film."""
    return f"{ms // 60_000:02d}:{ms // 1000 % 60:02d}"


def _server_picks(probe: ProbeResult, index: int | None) -> bool:
    """True when a server that decodes the shared file itself transcribes audio stream index.

    Such a server takes either the first audio stream (faster-whisper's decode_audio) or the
    one ffmpeg selects (a default-flagged stream, else the one with the most channels), so a
    file with several audio streams is shared only when both choices are the chosen stream.
    """
    audio = [t for t in probe.tracks if t.kind is TrackKind.AUDIO]
    if len(audio) < 2:
        return True
    first, others = audio[0], audio[1:]
    channels = first.channels or 0
    outranked = any(
        t.default or (not first.default and (t.channels or 0) > channels) for t in others
    )
    return first.index == index and not outranked

"""Stage 5 ``fuse`` (hybrid): align Whisper words to the subtitle reference, let the LLM fuse the
two texts per cue and score each cue (02-contracts.md sections 4.7 and 6.6, D-A8).

Batch boundaries are stored once in ``job_batches``; each finished batch is written to
``fuse/batch_NNN.json`` before its row is marked completed, so a restart redoes only the batches
without a valid file (lesson 7). The budget is checked before every batch.
"""

import asyncio
from collections.abc import Sequence
from typing import Any, ClassVar

from parlarr.core.models import CueFlag, SourceCue, Transcript, TranscriptSegment
from parlarr.jobs.context import BatchState
from parlarr.jobs.payloads import Resource, StageStatus
from parlarr.pipeline.align import AlignedCue, align, unheard_runs
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.segment import _NEXT_CUE_GAP_MS, batch_ranges, segment_transcript
from parlarr.pipeline.stages import StageId
from parlarr.pipeline.stages.transcribe import clock
from parlarr.pipeline.stages.translate import record_batch_usage
from parlarr.settings.sections.sources import SourceKind
from parlarr.translate.base import TranslationError
from parlarr.translate.fusion import (
    FusionCueInput,
    FusionRequest,
    FusionResult,
    LlmFuser,
    estimate_remaining_microusd,
)

LOW = CueFlag.LOW_CONFIDENCE.value
_MIN_RUN = 2  # a lone unheard cue (a song line, a shout) only counts in unheardCues
_MAX_RUN_WARNINGS = 5


def batch_name(index: int) -> str:
    return f"fuse/batch_{index:03d}.json"


def needs_model(cue: AlignedCue) -> bool:
    """Cues Whisper heard differently from the subtitle; identical letters keep the subtitle
    text as it is (nothing to fuse, no cost)."""
    return bool(cue.words) and cue.agreement < 1.0


def long_unheard_runs(aligned: Sequence[AlignedCue]) -> list[tuple[int, int, int]]:
    """(start_ms, latest end_ms, cues) of each run of at least _MIN_RUN consecutive subtitle
    cues, in time order, that no Whisper word fell into."""
    return [
        (run[0].start_ms, max(c.end_ms for c in run), len(run))
        for run in unheard_runs(aligned)
        if len(run) >= _MIN_RUN
    ]


def warn_unheard(ctx: StageContext, aligned: Sequence[AlignedCue]) -> None:
    """One hybrid_unheard warning for each of the longest unheard runs, in time order, and one
    that sums up the rest (issue #40)."""
    ranked = sorted(long_unheard_runs(aligned), key=lambda r: r[0] - r[1])  # longest first
    shown, rest = ranked[:_MAX_RUN_WARNINGS], ranked[_MAX_RUN_WARNINGS:]
    for start, end, count in sorted(shown):
        ctx.warn(
            "hybrid_unheard",
            f"Whisper heard nothing from {clock(start)} to {clock(end)}; the subtitle's "
            f"{count} lines were used",
        )
    if rest:
        stretches = f"{len(rest)} shorter stretch" + ("es" if len(rest) > 1 else "")
        ctx.warn(
            "hybrid_unheard",
            f"Whisper also heard nothing in {stretches}; the subtitle's "
            f"{sum(r[2] for r in rest)} lines were used there",
        )


def fused_cues(
    ctx: StageContext,
    aligned: Sequence[AlignedCue],
    fused: dict[int, str],
    extra: Sequence[SourceCue],
) -> list[PreparedCue]:
    """Subtitle cues with fused text and word timing, plus cues for words no subtitle covers,
    renumbered in time order."""
    hybrid = ctx.snapshot.sources.hybrid
    min_ms = ctx.snapshot.processing.segmentation.min_duration_ms
    cues: list[tuple[PreparedCue, int | None]] = []  # with the last word's end if heard
    for a in aligned:
        sub = a.cue
        last: int | None = None
        if a.words:  # timing from the words, at least min_duration_ms
            start = a.words[0].start_ms
            last = max(w.end_ms for w in a.words)
            end = max(last, start + min_ms, start + 1)
        else:  # Whisper skipped it (singing, crowd): the subtitle stays as it is
            start, end = sub.start_ms, sub.end_ms
        cue = PreparedCue(
            index=sub.index,
            start_ms=start,
            end_ms=end,
            text=fused.get(sub.index, sub.text),
            original_text=sub.text,
            whisper_text=a.whisper_text,
            confidence=a.agreement,
            flags=[LOW] if a.agreement < hybrid.min_confidence else [],
        )
        cues.append((cue, last))
    cues += [
        (
            PreparedCue(
                index=c.index,
                start_ms=c.start_ms,
                end_ms=c.end_ms,
                text=c.text,
                whisper_text=c.text,
                confidence=None,
                flags=[LOW],
            ),
            None,
        )
        for c in extra
    ]
    cues.sort(key=lambda p: (p[0].start_ms, p[0].end_ms, p[0].original_text is None))
    out = []
    for n, (cue, last) in enumerate(cues):
        update: dict[str, int] = {"index": n}
        if last is not None and n + 1 < len(cues):
            # A stretched cue stops short of the next one, as in segment_transcript.
            cap = max(cues[n + 1][0].start_ms - _NEXT_CUE_GAP_MS, last, cue.start_ms + 1)
            update["end_ms"] = min(cue.end_ms, cap)
        out.append(cue.model_copy(update=update))
    return out


class FuseStage:
    id: ClassVar[StageId] = StageId.FUSE
    artefacts: ClassVar[tuple[str, ...]] = ("fused.json",)

    def applies(self, ctx: StageContext) -> bool:
        plan = ctx.plan
        return plan is not None and plan.primary.kind is SourceKind.HYBRID

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        hybrid = ctx.snapshot.sources.hybrid
        processing = ctx.snapshot.processing
        translation = ctx.snapshot.translation
        language = ctx.need_language()
        transcript = ctx.work.read_model("transcript.json", Transcript)
        reference = ctx.work.read_list("source_cues.json", SourceCue)
        # CPU-bound on large or hostile references: off the event loop (SEC-37).
        aligned, unmatched = await asyncio.to_thread(
            align, transcript, reference, max_offset_ms=hybrid.max_offset_ms
        )
        inputs = [
            FusionCueInput(i=a.cue.index, subtitle=a.cue.text, whisper=a.whisper_text)
            for a in aligned
            if needs_model(a)
        ]
        ref = translation.models.fusion or translation.models.translation
        batches = await ctx.job.plan_batches(self.id, batch_ranges(len(inputs), hybrid.batch_size))
        total = len(batches)
        results: dict[int, FusionResult] = {}

        def report() -> None:
            ctx.progress(
                len(results) / total if total else 1.0,
                f"batch {len(results)}/{total}",
                done=len(results),
                total=total,
            )

        fuser = LlmFuser(translation)
        try:
            report()
            # ponytail: one batch at a time, so a restart resumes from the first incomplete
            # batch; run them concurrently like translate if fusion time matters.
            for batch in batches:
                part = inputs[batch.first_item : batch.last_item + 1]
                if not part:
                    continue
                cached = self._load(ctx, batch, part)
                if cached is not None:
                    results[batch.batch_index] = cached
                    continue
                await ctx.checkpoint()
                await ctx.ensure_budget(
                    estimate_remaining_microusd(
                        inputs[batch.first_item :],
                        batch_size=hybrid.batch_size,
                        settings=translation,
                        system_template=hybrid.system_template,
                        ref=ref,
                    ),
                    model=ref.model,
                )
                request = FusionRequest(
                    source_language=language.code,
                    cues=part,
                    title=ctx.title,
                    model=ref,
                    system_template=hybrid.system_template,
                    user_template=hybrid.user_template,
                )
                await ctx.job.set_batch(self.id, batch.batch_index, StageStatus.RUNNING)
                try:
                    async with ctx.resource(Resource.TRANSLATION):
                        result = await fuser.fuse_batch(request, checkpoint=ctx.checkpoint)
                except TranslationError as exc:
                    await ctx.job.set_batch(
                        self.id, batch.batch_index, StageStatus.FAILED, error=str(exc)
                    )
                    raise
                ctx.work.write_json(batch_name(batch.batch_index), result)  # file, then row
                cost = await record_batch_usage(ctx, "fusion", ref, result)
                await ctx.job.set_batch(
                    self.id,
                    batch.batch_index,
                    StageStatus.COMPLETED,
                    usage=result.usage,
                    cost_microusd=cost,
                )
                results[batch.batch_index] = result
                report()
        finally:
            await fuser.aclose()

        fused = {cue.i: cue.text for result in results.values() for cue in result.cues}
        # Words no subtitle cue covers become extra cues (already hallucination-filtered by the
        # transcriber; repeats are not collapsed again because they are single words here).
        extra = await asyncio.to_thread(
            segment_transcript,
            Transcript(
                segments=[
                    TranscriptSegment(start_ms=w.start_ms, end_ms=w.end_ms, text=w.text, words=[w])
                    for w in unmatched
                ]
            ),
            processing.segmentation,
            processing.hallucination.model_copy(update={"collapse_repeats": False}),
            keep_music=processing.cleaning.keep_music,
        )
        cues = fused_cues(ctx, aligned, fused, extra)
        ctx.work.write_json("fused.json", cues)
        # After the last batch, so a run resumed after a budget pause warns only once.
        warn_unheard(ctx, aligned)
        return {
            "batches": total,
            "cues": len(cues),
            "fusedCues": len(inputs),
            "lowConfidence": sum(1 for c in cues if LOW in c.flags),
            "extraCues": len(extra),
            "unheardCues": sum(1 for a in aligned if not a.words),
        }

    def _load(
        self, ctx: StageContext, batch: BatchState, part: Sequence[FusionCueInput]
    ) -> FusionResult | None:
        """A completed batch's file, if it exists, validates and holds exactly its cues."""
        name = batch_name(batch.batch_index)
        if batch.status is not StageStatus.COMPLETED or not ctx.work.valid_model(
            name, FusionResult
        ):
            return None
        result = ctx.work.read_model(name, FusionResult)
        return result if [c.i for c in result.cues] == [c.i for c in part] else None

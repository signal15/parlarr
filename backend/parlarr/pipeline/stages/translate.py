"""Stage 8 ``translate``: batched LLM translation with validation and repair
(01-architecture.md section 4.5, 02-contracts.md section 4.4).

Batch boundaries are stored once in ``job_batches``. Each finished batch is written to
``translate/batch_NNN.json`` before its row is marked completed, so a restart redoes only the
batches without a valid file (lesson 7). The budget is checked before every batch.
"""

import asyncio
from collections.abc import Sequence
from typing import Any, ClassVar, Literal

from parlarr.core.models import SourceCue
from parlarr.jobs.context import BatchState
from parlarr.jobs.payloads import Resource, StageStatus
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.merge import merge_batches
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.segment import batch_ranges
from parlarr.pipeline.stages import StageId
from parlarr.pipeline.stages.transliterate import line_b
from parlarr.renderer.inline import UNSPACED_SCRIPTS
from parlarr.settings.sections.translation import ModelRef
from parlarr.translate.base import TranslationError
from parlarr.translate.batch import (
    BatchRequest,
    BatchResult,
    ContextCue,
    ReferenceLine,
    TranslateCueInput,
)
from parlarr.translate.cost import estimate_remaining_microusd
from parlarr.translate.fusion import FusionResult


def first_error(group: BaseExceptionGroup[Any]) -> BaseException:
    """The first real error of a task group (not a sibling's cancellation)."""
    for exc in group.exceptions:
        if isinstance(exc, BaseExceptionGroup):
            return first_error(exc)
        if not isinstance(exc, asyncio.CancelledError):
            found: BaseException = exc
            return found
    first: BaseException = group.exceptions[0]
    return first


def unspaced(ctx: StageContext) -> bool:
    return ctx.language is not None and ctx.language.script in UNSPACED_SCRIPTS


def avg_chars(cues: Sequence[PreparedCue]) -> float:
    return sum(len(c.text) for c in cues) / len(cues) if cues else 0.0


def reference_cues(ctx: StageContext) -> list[SourceCue] | None:
    if not ctx.work.exists("native_reference.json"):
        return None
    return ctx.work.read_list("native_reference.json", SourceCue)


def batch_request(
    ctx: StageContext,
    cues: Sequence[PreparedCue],
    context: Sequence[PreparedCue],
    reference: Sequence[SourceCue] | None,
    model: ModelRef | None = None,
) -> BatchRequest:
    language = ctx.need_language()
    plan = line_b(language, ctx.snapshot)
    start, end = min(c.start_ms for c in cues), max(c.end_ms for c in cues)
    lines = (
        None
        if reference is None
        else [
            ReferenceLine(start_ms=r.start_ms, end_ms=r.end_ms, text=r.text)
            for r in reference
            if r.start_ms < end and r.end_ms > start
        ]
    )
    return BatchRequest(
        source_language=language.code,
        target_language=ctx.snapshot.languages.native_language,
        cues=[TranslateCueInput(i=c.index, text=c.text) for c in cues],
        context=[ContextCue(i=c.index, text=c.text, natural=None) for c in context],
        reference=lines,
        translit=plan.spec() if plan else None,
        title=ctx.video.stem,
        model=model or ctx.snapshot.translation.models.translation,
    )


async def record_batch_usage(
    ctx: StageContext,
    task: Literal["translation", "fusion"],
    ref: ModelRef,
    result: BatchResult | FusionResult,
) -> int | None:
    """One ledger row per model the batch used: ``ref`` under ``task``, the in-batch
    review-model fallback under ``review`` at its own price (issue #171). Returns the cost for
    the batch row: the sum of the known costs, None when no model has a price."""
    # A result without the per-model split (a Translator that does not fill it) is billed
    # whole under ``ref``, so no tokens are left out of the ledger.
    costs = [
        await ctx.record_usage(
            task if model == ref else "review", model.provider, model.model, usage
        )
        for model, usage in result.usage_by_model or [(ref, result.usage)]
    ]
    known = [cost for cost in costs if cost is not None]
    return sum(known) if known else None


def batch_name(index: int) -> str:
    return f"translate/batch_{index:03d}.json"


class TranslateStage:
    id: ClassVar[StageId] = StageId.TRANSLATE
    artefacts: ClassVar[tuple[str, ...]] = ("translated.json",)

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        settings = ctx.snapshot.translation
        prepared = ctx.work.read_list("prepared.json", PreparedCue)
        reference = reference_cues(ctx)
        batches = await ctx.job.plan_batches(
            self.id, batch_ranges(len(prepared), settings.batch_size)
        )
        results: dict[int, BatchResult] = {}
        for batch in batches:
            if batch.status is StageStatus.COMPLETED:
                cached = self._load(ctx, batch, prepared)
                if cached is not None:
                    results[batch.batch_index] = cached
        todo = [b for b in batches if b.batch_index not in results]
        total = len(batches)
        translator = await ctx.translator()
        ref = settings.models.translation
        avg = avg_chars(prepared)
        # Warn about a missing extra or scheme once: not again when every batch is on disk.
        translit = line_b(ctx.need_language(), ctx.snapshot, ctx.warn if todo else None) is not None

        def report() -> None:
            ctx.progress(
                len(results) / total,
                f"batch {len(results)}/{total}",
                done=len(results),
                total=total,
            )

        async def translate(batch: BatchState) -> None:
            cues = prepared[batch.first_item : batch.last_item + 1]
            context = prepared[max(0, batch.first_item - settings.context_cues) : batch.first_item]
            request = batch_request(ctx, cues, context, reference)
            await ctx.job.set_batch(self.id, batch.batch_index, StageStatus.RUNNING)
            try:
                async with ctx.resource(Resource.TRANSLATION):
                    result = await translator.translate_batch(request, checkpoint=ctx.checkpoint)
            except TranslationError as exc:
                await ctx.job.set_batch(
                    self.id, batch.batch_index, StageStatus.FAILED, error=str(exc)
                )
                raise
            ctx.work.write_json(batch_name(batch.batch_index), result)  # file first, then row
            cost = await record_batch_usage(ctx, "translation", ref, result)
            await ctx.job.set_batch(
                self.id,
                batch.batch_index,
                StageStatus.COMPLETED,
                usage=result.usage,
                cost_microusd=cost,
            )
            results[batch.batch_index] = result
            report()

        report()
        slots = asyncio.Semaphore(settings.concurrency)
        try:
            async with asyncio.TaskGroup() as group:
                for batch in todo:
                    await slots.acquire()
                    await ctx.checkpoint()
                    remaining = sum(
                        b.last_item - b.first_item + 1
                        for b in batches
                        if b.batch_index not in results
                    )
                    await ctx.ensure_budget(
                        estimate_remaining_microusd(
                            remaining_cues=remaining,
                            avg_chars=avg,
                            settings=settings,
                            ref=ref,
                            translit=translit,
                            source_language=ctx.language.code if ctx.language else None,
                        ),
                        model=ref.model,
                    )
                    task = group.create_task(translate(batch))
                    task.add_done_callback(lambda _task: slots.release())
        except BaseExceptionGroup as group:
            raise first_error(group) from None

        translated = [cue for index in sorted(results) for cue in results[index].cues]
        cues, missing = merge_batches(prepared, translated, unspaced=unspaced(ctx))
        ctx.work.write_json("translated.json", cues)
        return {"batches": total, "cues": len(cues), "missing": missing}

    def _load(
        self, ctx: StageContext, batch: BatchState, prepared: Sequence[PreparedCue]
    ) -> BatchResult | None:
        """A completed batch's file, if it exists, validates and holds exactly its cues."""
        name = batch_name(batch.batch_index)
        if not ctx.work.valid_model(name, BatchResult):
            return None
        result = ctx.work.read_model(name, BatchResult)
        wanted = [c.index for c in prepared[batch.first_item : batch.last_item + 1]]
        return result if [c.i for c in result.cues] == wanted else None

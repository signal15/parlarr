"""Stage 10 ``verify``: index ranges, counts, the contamination guard, empty fields and
duplicate runs (``pipeline.verify``); failing cues are re-translated once with the review
model, then the cue set is stored (02-contracts.md section 6.5). Cues that still fail block the
job (D-A10): nothing is dropped or filled in silently."""

import asyncio
from typing import Any, ClassVar

from parlarr.core.errors import ParlarrError
from parlarr.core.models import Cue, CueFlag
from parlarr.db.session import session_scope
from parlarr.jobs.payloads import Resource
from parlarr.pipeline.context import StageContext
from parlarr.pipeline.cuestore import save_cue_set
from parlarr.pipeline.merge import merge_batches
from parlarr.pipeline.models import PreparedCue
from parlarr.pipeline.stages import StageId
from parlarr.pipeline.stages.translate import avg_chars, batch_request, reference_cues, unspaced
from parlarr.pipeline.stages.transliterate import apply_line_b, line_b, vocalized_by_cue
from parlarr.pipeline.verify import BLOCKING, verify
from parlarr.translate.cost import estimate_remaining_microusd

_REVIEW = BLOCKING | {"low_similarity", "duplicate_run"}
_FLAGS = {"low_similarity": CueFlag.CONTAMINATION_SUSPECT, "duplicate_run": CueFlag.LOW_CONFIDENCE}


class VerifyStage:
    id: ClassVar[StageId] = StageId.VERIFY
    artefacts: ClassVar[tuple[str, ...]] = ("verified.json", "verify_report.json")

    def applies(self, ctx: StageContext) -> bool:
        return True

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        plan, language = ctx.need_plan(), ctx.need_language()
        config = ctx.snapshot.processing.verify
        prepared = ctx.work.read_list("prepared.json", PreparedCue)
        source = (
            "transliterated.json" if ctx.work.exists("transliterated.json") else "translated.json"
        )
        cues = ctx.work.read_list(source, Cue)
        report = verify(prepared, cues, config)
        redo = {issue.index for issue in report.issues if issue.code in _REVIEW}
        subset = [p for p in prepared if p.index in redo]
        if subset:
            plan_b = line_b(language, ctx.snapshot)
            settings = ctx.snapshot.translation
            review = settings.models.review or settings.models.translation
            ctx.progress(0.2, f"re-translating {len(subset)} cues with the review model")
            await ctx.checkpoint()
            await ctx.ensure_budget(
                estimate_remaining_microusd(
                    remaining_cues=len(subset),
                    avg_chars=avg_chars(subset),
                    settings=settings,
                    ref=review,
                    translit=plan_b is not None,
                    source_language=language.code,
                ),
                model=review.model,
            )
            translator = await ctx.translator()
            request = batch_request(ctx, subset, [], reference_cues(ctx))
            async with ctx.resource(Resource.TRANSLATION):
                result = await translator.review_batch(request, checkpoint=ctx.checkpoint)
            await ctx.record_usage("review", review.provider, review.model, result.usage)
            fixed, _ = merge_batches(subset, result.cues, unspaced=unspaced(ctx))
            if plan_b is not None:  # the re-translated cues get line B like the others
                fixed, _ = await asyncio.to_thread(
                    apply_line_b, plan_b, fixed, vocalized_by_cue([result])
                )
            merged = {c.index: c for c in cues} | {c.index: c for c in fixed}
            cues = [merged[p.index] for p in prepared if p.index in merged]
            report = verify(prepared, cues, config)
        if not report.passed:
            blocking = [issue for issue in report.issues if issue.code in BLOCKING]
            detail = "; ".join(f"cue {i.index}: {i.message}" for i in blocking[:5])
            indices = ", ".join(str(i) for i in sorted({i.index for i in blocking}))
            raise ParlarrError(
                f"cues {indices} failed verification after the review model ({detail})",
                code="validation_failed",
            )
        flags: dict[int, set[str]] = {}
        for issue in report.issues:
            if issue.code in _FLAGS:
                flags.setdefault(issue.index, set()).add(_FLAGS[issue.code].value)
        cues = [
            c.model_copy(update={"flags": list(dict.fromkeys([*c.flags, *sorted(flags[c.index])]))})
            if c.index in flags
            else c
            for c in cues
        ]
        ctx.work.write_json("verified.json", cues)
        ctx.work.write_json("verify_report.json", report)
        async with session_scope() as session:
            ctx.cue_set_id = await save_cue_set(
                str(ctx.video), language.code, ctx.job.job_id, plan, cues, session
            )
        return {
            "cueSetId": ctx.cue_set_id,
            "cues": len(cues),
            "issues": len(report.issues),
            "reviewed": len(subset),
        }

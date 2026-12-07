"""Stage 10 ``verify``: index ranges, counts, the contamination guard, empty fields and
duplicate runs (``pipeline.verify``); failing cues are re-translated with the review model, and
cues that still have a blocking issue are asked again, up to two more passes; then the cue set
is stored (02-contracts.md section 6.5). A few cues (at most max(5, 2 %) of them) that still
lack only a gloss or a transliteration keep the rest: that line is left out and the cue is
flagged ``needs_gloss`` and reported. Any other cue that still fails blocks the job (D-A10):
nothing is dropped or filled in silently."""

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
from parlarr.pipeline.verify import BLOCKING, fill_in, left_out, verify
from parlarr.translate.cost import estimate_remaining_microusd

_REVIEW = BLOCKING | {"low_similarity", "duplicate_run"}
_FLAGS = {"low_similarity": CueFlag.CONTAMINATION_SUSPECT, "duplicate_run": CueFlag.LOW_CONFIDENCE}
_PASSES = 3  # the first review pass and up to two more for cues still blocked
_FILLABLE = frozenset({"empty_field", "translit_length"})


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
        plan_b = line_b(language, ctx.snapshot)
        settings = ctx.snapshot.translation
        review = settings.models.review or settings.models.translation
        reviewed = 0
        for attempt in range(_PASSES):
            subset = [p for p in prepared if p.index in redo]
            if not subset:
                break
            reviewed = reviewed or len(subset)
            ctx.progress(
                0.2 + 0.2 * attempt,
                f"re-translating {len(subset)} cues with the review model (pass {attempt + 1})",
            )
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
            redo = {issue.index for issue in report.issues if issue.code in BLOCKING}
        blocking = [issue for issue in report.issues if issue.code in BLOCKING]
        unresolved = sorted({issue.index for issue in blocking})
        filled = (
            unresolved
            if all(issue.code in _FILLABLE for issue in blocking)
            and len(unresolved) <= max(5, len(prepared) * 2 // 100)
            else []
        )
        gone = {c.index: left_out(c) for c in cues if c.index in filled}
        if filled:
            cues = [fill_in(c) if c.index in filled else c for c in cues]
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
        if filled:
            missing = "; ".join(
                f"without a {line}: cues {', '.join(str(i) for i in filled if line in gone[i])}"
                for line in ("gloss", "transliteration")
                if any(line in gone[i] for i in filled)
            )
            ctx.warn(
                "needs_gloss",
                f"Lines flagged for review, {missing}. Add the missing lines in Review,"
                " then re-render.",
            )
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
            "reviewed": reviewed,
            "needsGloss": len(filled),
        }

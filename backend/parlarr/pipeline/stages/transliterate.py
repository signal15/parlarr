"""Stage 9 ``transliterate``: line B from the transliteration library, cross-checked against the
LLM's line B; the language's authority (its adapter's, or registry.AUTHORITIES) picks the line
and a disagreement flags the cue ``translit_mismatch`` (01-architecture.md section 4.3,
02-contracts.md section 5).

``line_b`` decides, from the job's settings snapshot, whether a language gets line B and with
which scheme; the translate stage uses it to ask the LLM for line B, verify for re-translated
cues.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from parlarr.core.errors import ParlarrError
from parlarr.core.languages import Language
from parlarr.core.models import Cue, CueFlag
from parlarr.core.scripts import needs_transliteration
from parlarr.pipeline.context import PipelineSnapshot, StageContext
from parlarr.pipeline.stages import StageId
from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.translate.batch import BatchResult, TranslitSpec
from parlarr.transliterate import registry
from parlarr.transliterate.base import LLM_HINT, LLM_SCHEME, Transliterator


@dataclass(frozen=True)
class LineB:
    language: str
    scheme: str
    adapter: Transliterator | None  # None: the LLM's line B is used as it is
    settings: TransliterationSettings

    def spec(self) -> TranslitSpec:
        if self.adapter is None:
            return TranslitSpec(scheme=self.scheme, instructions=LLM_HINT, want_vocalized=False)
        return TranslitSpec(
            scheme=self.scheme,
            instructions=self.adapter.prompt_hint(self.scheme),
            want_vocalized=self.adapter.wants_vocalized(self.scheme, self.settings),
        )


def line_b(
    language: Language,
    snapshot: PipelineSnapshot,
    warn: Callable[[str, str], None] | None = None,
) -> LineB | None:
    """Line B for ``language``, or None when its script needs none, its learning-language toggle
    is off, or no adapter is installed and the LLM fallback is off. ``warn`` receives a missing
    extra and an unknown configured scheme."""
    settings = snapshot.transliteration or TransliterationSettings()
    learning = snapshot.languages.learning(language.code)
    if not needs_transliteration(language.script) or (learning and not learning.transliteration):
        return None
    configured = learning.scheme if learning else None
    adapter = registry.get(language.code)
    if adapter is None:
        missing = registry.availability(language.code).missing_extra
        if missing and warn:
            then = "the translation model writes line B" if settings.llm_fallback else "no line B"
            warn(
                "translit_unavailable",
                f"Transliteration for {language.name} needs the '{missing}' extra; {then}",
            )
        return (
            LineB(language.code, LLM_SCHEME.id, None, settings) if settings.llm_fallback else None
        )
    scheme = registry.resolve_scheme(language.code, configured) or adapter.default_scheme
    if configured and configured != scheme and warn:
        warn(
            "translit_scheme_unknown",
            f"Unknown transliteration scheme {configured!r} for {language.name}; using {scheme}",
        )
    return LineB(language.code, scheme, adapter, settings)


def apply_line_b(
    plan: LineB, cues: Sequence[Cue], vocalized: Mapping[int, Sequence[str] | None]
) -> tuple[list[Cue], int]:
    """Line B for each cue (library reading vs the LLM's, by authority), the mismatch flag and
    the number of mismatching cues. Blocking (the libraries are synchronous): run it in a worker
    thread."""
    out, mismatches = [], 0
    for cue in cues:
        library = (
            None
            if plan.adapter is None
            else plan.adapter.transliterate(
                cue.tokens,
                language=plan.language,
                scheme=plan.scheme,
                vocalized=vocalized.get(cue.index),
            )
        )
        translit, mismatch = registry.choose_line_b(
            cue.tokens, cue.translit, library, plan.adapter, plan.scheme, language=plan.language
        )
        mismatches += mismatch
        flags = list(cue.flags)
        if mismatch and plan.settings.flag_disagreements and CueFlag.TRANSLIT_MISMATCH not in flags:
            flags.append(CueFlag.TRANSLIT_MISMATCH.value)
        out.append(cue.model_copy(update={"translit": translit, "flags": flags}))
    return out, mismatches


def vocalized_by_cue(results: Sequence[BatchResult]) -> dict[int, Sequence[str] | None]:
    return {cue.i: cue.vocalized for result in results for cue in result.cues}


CHUNK = 200  # cues per worker-thread call, with a checkpoint between calls


class TransliterateStage:
    id: ClassVar[StageId] = StageId.TRANSLITERATE
    artefacts: ClassVar[tuple[str, ...]] = ("transliterated.json",)

    def applies(self, ctx: StageContext) -> bool:
        return ctx.language is not None and line_b(ctx.language, ctx.snapshot) is not None

    async def run(self, ctx: StageContext) -> dict[str, Any] | None:
        plan = line_b(ctx.need_language(), ctx.snapshot)
        if plan is None:  # applies() said otherwise; the settings snapshot does not change
            raise ParlarrError("transliterate ran without line B", code="internal_error")
        cues = ctx.work.read_list("translated.json", Cue)
        batches = sorted(ctx.work.root.glob("translate/batch_*.json"))
        vocalized = vocalized_by_cue(
            [ctx.work.read_model(str(p.relative_to(ctx.work.root)), BatchResult) for p in batches]
        )
        result: list[Cue] = []
        mismatches = 0
        for start in range(0, len(cues), CHUNK):
            await ctx.checkpoint()
            part, found = await asyncio.to_thread(
                apply_line_b, plan, cues[start : start + CHUNK], vocalized
            )
            result += part
            mismatches += found
            ctx.progress(len(result) / len(cues), f"{len(result)}/{len(cues)} cues")
        ctx.work.write_json("transliterated.json", result)
        return {
            "scheme": plan.scheme,
            "library": plan.adapter is not None,
            "cues": len(result),
            "mismatches": mismatches,
        }

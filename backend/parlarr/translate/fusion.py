"""Hybrid fusion (docs/design/02-contracts.md section 4.7, spec section 3 stage 4).

For each cue the model gets the subtitle text and what Whisper heard. It keeps the spoken wording
and takes spelling, names, slang and speaker dashes from the subtitle (lessons 4 and 5).
Validation, repair requests, resume from the first missing cue and the review-model retry follow
the batch protocol of section 4.4.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import Field

from parlarr.core.models import CamelModel
from parlarr.settings.sections.sources import (
    DEFAULT_FUSION_SYSTEM_TEMPLATE,
    DEFAULT_FUSION_USER_TEMPLATE,
)
from parlarr.settings.sections.translation import ModelRef, TranslationSettings
from parlarr.translate.base import CheckpointFn, LlmRequest, TokenUsage, TranslationError
from parlarr.translate.batch import (
    MISSING,
    REFUSAL_STOPS,
    REFUSED,
    CueProblem,
    LlmTranslator,
    ModelUsage,
    add_usage,
    total_usage,
)
from parlarr.translate.cost import CUE_IN, cost_microusd, estimate_tokens, find_price
from parlarr.translate.prompts import language_name, render

__all__ = [
    "DEFAULT_SYSTEM",
    "DEFAULT_USER",
    "FUSION_SCHEMA",
    "SCHEMA_NAME",
    "FusedCue",
    "FusionCueInput",
    "FusionRequest",
    "FusionResult",
    "LlmFuser",
    "estimate_remaining_microusd",
    "validate_fusion",
]

logger = logging.getLogger(__name__)

DEFAULT_SYSTEM = DEFAULT_FUSION_SYSTEM_TEMPLATE
DEFAULT_USER = DEFAULT_FUSION_USER_TEMPLATE
SCHEMA_NAME = "parlarr_fusion_batch"

FUSION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cues"],
    "properties": {
        "cues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["i", "text", "notes"],
                "properties": {
                    "i": {"type": "integer"},
                    "text": {"type": "string"},
                    "notes": {"type": "array", "items": {"type": "string"}},
                },
            },
        }
    },
}

# Internal and not user-editable: re-requests only the cues whose answers failed validation.
REPAIR_TEMPLATE = """\
Your previous answer had these problems:
$problems

Combine only these $cue_count cues again, following every rule:
$cues_json
"""


class FusionCueInput(CamelModel):
    i: int
    subtitle: str  # subtitle text (spelling, names, slang, speaker dashes)
    whisper: str  # what Whisper heard (spoken wording)


class FusionRequest(CamelModel):
    source_language: str
    cues: list[FusionCueInput]
    title: str | None
    model: ModelRef
    system_template: str
    user_template: str


class FusedCue(CamelModel):
    i: int
    text: str  # final source-language text
    notes: list[str]


class FusionResult(CamelModel):
    cues: list[FusedCue]  # exactly one per requested cue, request order
    usage: TokenUsage  # all requests together
    requests: int  # provider calls including repairs
    model: str
    # Per model, as BatchResult.usage_by_model: the fusion model, then the review model if the
    # fallback ran. Batch files written before this field load with [].
    usage_by_model: list[ModelUsage] = Field(default_factory=list)


def cues_json(cues: Sequence[FusionCueInput]) -> str:
    """One ``{"i", "subtitle", "whisper"}`` object per line inside a JSON array."""
    lines = (
        json.dumps({"i": c.i, "subtitle": c.subtitle, "whisper": c.whisper}, ensure_ascii=False)
        for c in cues
    )
    return "[\n" + ",\n".join(lines) + "\n]"


def template_values(request: FusionRequest, cues: Sequence[FusionCueInput]) -> dict[str, str]:
    return {
        "source_language": request.source_language,
        "source_language_name": language_name(request.source_language),
        "title": request.title or "",  # the library title or nothing, never the file name
        "cue_count": str(len(cues)),
        "cues_json": cues_json(cues),
        "schema_json": json.dumps(FUSION_SCHEMA),
    }


def validate_fusion(
    data: Mapping[str, Any], cues: Sequence[FusionCueInput]
) -> tuple[list[FusedCue], list[CueProblem]]:
    """Validate a model answer: an object with "cues"; each ``i`` requested and present once;
    ``text`` a non-blank string; ``notes`` a list of strings. Missing cues are problems. Valid
    cues come back in request order."""
    wanted = {cue.i for cue in cues}
    items = data.get("cues") if isinstance(data, Mapping) else None
    valid: dict[int, FusedCue] = {}
    seen: set[int] = set()
    problems: list[CueProblem] = []
    for item in items if isinstance(items, list) else []:
        i = item.get("i") if isinstance(item, Mapping) else None
        if not isinstance(i, int) or isinstance(i, bool):
            continue  # unattributable; its cue is reported as missing
        if i not in wanted:
            problems.append(CueProblem(i=i, message="was not requested"))
            continue
        if i in seen:
            valid.pop(i, None)
            problems.append(CueProblem(i=i, message="appears more than once"))
            continue
        seen.add(i)
        text, notes = item.get("text"), item.get("notes") or []
        if not isinstance(text, str) or not text.strip():
            problems.append(CueProblem(i=i, message="text is empty"))
        elif not isinstance(notes, list) or not all(isinstance(n, str) for n in notes):
            problems.append(CueProblem(i=i, message="notes must be a list of strings"))
        else:
            valid[i] = FusedCue(i=i, text=text.strip(), notes=notes)
    problems.extend(CueProblem(i=c.i, message=MISSING) for c in cues if c.i not in seen)
    return [valid[c.i] for c in cues if c.i in valid], problems


class LlmFuser(LlmTranslator):
    """Fuses batches with the configured providers; shares the translator's provider cache."""

    async def fuse_batch(self, request: FusionRequest, *, checkpoint: CheckpointFn) -> FusionResult:
        """One request, repair requests for invalid or missing cues (an answer cut short resumes
        from the first missing cue without using a repair), then one try with the review model.
        Raises TranslationError naming the cues that still fail."""
        s = self._settings
        system = render(request.system_template, template_values(request, request.cues))
        done: dict[int, FusedCue] = {}
        problems: dict[int, str] = {}
        pending = list(request.cues)
        spent: list[ModelUsage] = []
        requests, model = 0, request.model.model

        async def ask(ref: ModelRef, user: str) -> int:
            nonlocal requests, model, pending
            await checkpoint()
            response = await self._provider(ref).complete_json(
                LlmRequest(
                    model=ref.model,
                    system=system,
                    user=user,
                    schema_name=SCHEMA_NAME,
                    json_schema=FUSION_SCHEMA,
                    temperature=s.temperature,
                    max_output_tokens=s.max_output_tokens,
                    timeout_s=s.request_timeout_s,
                )
            )
            requests += 1
            add_usage(spent, ref, response.usage)
            model = response.model
            valid, found = validate_fusion(response.data or {}, pending)
            done.update((cue.i, cue) for cue in valid)
            pending = [cue for cue in pending if cue.i not in done]
            problems.clear()
            problems.update((p.i, p.message) for p in found if p.i not in done)
            if response.stop_reason in REFUSAL_STOPS:
                logger.warning("%s declined to answer a fusion batch", ref.model)
                for cue in pending:
                    if problems.get(cue.i, MISSING) == MISSING:
                        problems[cue.i] = REFUSED
            return len(valid)

        def user_message(cues: Sequence[FusionCueInput]) -> str:
            sub = request.model_copy(update={"cues": list(cues)})
            return render(request.user_template, template_values(sub, cues))

        progress = await ask(request.model, user_message(request.cues))
        repairs_left = s.repair_attempts
        while pending:
            resume = progress > 0 and all(problems.get(c.i, MISSING) == MISSING for c in pending)
            if not resume:
                if repairs_left == 0:
                    break
                repairs_left -= 1
            values = template_values(request, pending)
            values["problems"] = "\n".join(
                f"- cue {c.i}: {problems.get(c.i, MISSING)}" for c in pending
            )
            progress = await ask(request.model, render(REPAIR_TEMPLATE, values))

        review = s.models.review
        if pending and review is not None and review != request.model:
            await ask(review, user_message(pending))

        if pending:
            # Same codes as translate_batch: answers that failed validation after repair are
            # validation_failed; missing or refused cues are translation_failed (D-A17).
            invalid_only = all(
                problems.get(cue.i, MISSING) not in (MISSING, REFUSED) for cue in pending
            )
            detail = "; ".join(f"cue {c.i}: {problems.get(c.i, MISSING)}" for c in pending[:5])
            raise TranslationError(
                f"cues {', '.join(str(c.i) for c in pending)} could not be fused ({detail})",
                code="validation_failed" if invalid_only else "translation_failed",
            )
        return FusionResult(
            cues=[done[cue.i] for cue in request.cues],
            usage=total_usage(spent),
            requests=requests,
            model=model,
            usage_by_model=spent,
        )


def estimate_remaining_microusd(
    cues: Sequence[FusionCueInput],
    *,
    batch_size: int,
    settings: TranslationSettings,
    system_template: str,
    ref: ModelRef,
) -> int | None:
    """Cost of fusing ``cues`` (budget check before each batch): per batch the system prompt,
    per cue both texts in and the subtitle-length text out (the section 4.6 fusion formula,
    with the real texts instead of an average)."""
    price = find_price(settings.price_table, ref)
    if price is None:
        return None
    if not cues:
        return 0
    batches = math.ceil(len(cues) / batch_size)
    usage = TokenUsage(
        input_tokens=batches * estimate_tokens(system_template)
        + sum(CUE_IN + estimate_tokens(c.subtitle) + estimate_tokens(c.whisper) for c in cues),
        output_tokens=sum(CUE_IN + estimate_tokens(c.subtitle) for c in cues),
    )
    return cost_microusd(usage, price)

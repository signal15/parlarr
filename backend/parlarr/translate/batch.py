"""Batch translation with schema validation, repair requests, resume from the first missing cue
and a review-model fallback (docs/design/02-contracts.md sections 4.2 and 4.4)."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from pydantic import Field

from parlarr.core.models import CamelModel, LitPair
from parlarr.settings.sections.translation import ModelRef, TranslationSettings
from parlarr.translate.base import (
    CheckpointFn,
    LlmProvider,
    LlmRequest,
    TokenUsage,
    TranslationError,
)
from parlarr.translate.prompts import render, repair_message, template_values
from parlarr.translate.providers import build_provider
from parlarr.translate.schema import SCHEMA_NAME, TRANSLATION_SCHEMA

__all__ = [
    "BatchRequest",
    "BatchResult",
    "ContextCue",
    "CueProblem",
    "LlmTranslator",
    "ModelUsage",
    "ReferenceLine",
    "TranslateCueInput",
    "TranslatedCue",
    "TranslationError",
    "Translator",
    "TranslitSpec",
    "validate_batch",
]

logger = logging.getLogger(__name__)


class TranslateCueInput(CamelModel):
    i: int  # cue index (stable across the job)
    text: str  # source text to translate (fused text in hybrid)


class ContextCue(CamelModel):
    i: int
    text: str
    natural: str | None


class ReferenceLine(CamelModel):
    start_ms: int
    end_ms: int
    text: str  # native-language subtitle line (reference mode only)


class TranslitSpec(CamelModel):
    scheme: str  # scheme id (02-contracts.md section 5)
    instructions: str  # inserted as $translit_instructions
    want_vocalized: bool


class BatchRequest(CamelModel):
    source_language: str
    target_language: str
    cues: list[TranslateCueInput]
    context: list[ContextCue]
    reference: list[ReferenceLine] | None
    translit: TranslitSpec | None
    title: str | None  # "Invented Film (2021)"
    model: ModelRef


class TranslatedCue(CamelModel):
    i: int
    tokens: list[str]
    translit: list[str] | None
    vocalized: list[str] | None
    lit: list[LitPair]
    natural: str
    notes: list[str]


ModelUsage = tuple[ModelRef, TokenUsage]  # a model and the tokens it was billed for


class BatchResult(CamelModel):
    cues: list[TranslatedCue]  # exactly one per requested cue, request order
    usage: TokenUsage  # all requests together
    requests: int  # provider calls including repairs
    model: str
    # The tokens of each model the batch used, in first-use order: the request's model, then
    # the review-model fallback if it ran. Each is billed under its own model and price. Batch
    # files written before this field load with [].
    usage_by_model: list[ModelUsage] = Field(default_factory=list)


class CueProblem(CamelModel):
    i: int
    message: str  # e.g. "lit[2].token 7 is out of range (6 tokens)"
    # The parsed cue when its only problem is EMPTY_LIT: the batch keeps it if every repair
    # request comes back without a gloss too.
    cue: TranslatedCue | None = None


MISSING = "missing from the answer"
EMPTY_LIT = "lit is empty: give at least one gloss for the words of this cue"
REFUSED = "the model declined to answer (refusal)"
# Anthropic stop_reason and OpenAI-compatible finish_reason of an answer withheld by the provider.
REFUSAL_STOPS = frozenset({"refusal", "content_filter"})


class Translator(Protocol):
    async def translate_batch(
        self, request: BatchRequest, *, checkpoint: CheckpointFn
    ) -> BatchResult: ...


class LlmTranslator:
    """Translates batches with the configured providers (built on first use unless given)."""

    def __init__(
        self, settings: TranslationSettings, providers: Mapping[str, LlmProvider] | None = None
    ) -> None:
        self._settings = settings
        self._providers: dict[str, LlmProvider] = dict(providers or {})
        self._owned: list[LlmProvider] = []

    def _provider(self, ref: ModelRef) -> LlmProvider:
        if ref.provider not in self._providers:
            provider = build_provider(ref.provider, self._settings)
            self._providers[ref.provider] = provider
            self._owned.append(provider)
        return self._providers[ref.provider]

    async def aclose(self) -> None:
        for provider in self._owned:
            self._providers.pop(provider.name, None)
            await provider.aclose()
        self._owned.clear()

    async def translate_batch(
        self, request: BatchRequest, *, checkpoint: CheckpointFn
    ) -> BatchResult:
        """Run the batch protocol: one request, then repair requests for cues that failed
        validation or are missing (resuming from the first missing cue), then one try with the
        review model. A cue whose only problem is still an empty lit (EMPTY_LIT) comes back with
        it; raises TranslationError naming the cues that still fail otherwise."""
        s = self._settings
        reference = request.reference if s.reference_mode else None
        system = render(s.system_template, template_values(request, request.cues, reference))
        user = render(s.user_template, template_values(request, request.cues, reference))
        done: dict[int, TranslatedCue] = {}
        problems: dict[int, str] = {}
        pending = list(request.cues)
        glossless: dict[int, TranslatedCue] = {}  # cues answered with only EMPTY_LIT wrong
        spent: list[ModelUsage] = []
        requests, model = 0, request.model.model
        repairs_left = s.repair_attempts

        async def ask(ref: ModelRef, user_message: str) -> int:
            """Send one request for ``pending``; returns how many cues it completed."""
            nonlocal requests, model, pending
            await checkpoint()
            response = await self._provider(ref).complete_json(
                self._llm_request(ref, system, user_message)
            )
            requests += 1
            add_usage(spent, ref, response.usage)
            model = response.model
            subset = request.model_copy(update={"cues": pending})
            valid, found = validate_batch(response.data or {}, subset)
            done.update((cue.i, cue) for cue in valid)
            glossless.update((p.i, p.cue) for p in found if p.cue is not None)
            pending = [cue for cue in pending if cue.i not in done]
            problems.clear()
            problems.update((p.i, p.message) for p in found if p.i not in done)
            if response.stop_reason in REFUSAL_STOPS:
                logger.warning(
                    "%s declined to answer (%s) for cues %s",
                    ref.model,  # the configured id; the reported one is provider-controlled
                    response.stop_reason,
                    ", ".join(str(c.i) for c in pending),
                )
                for cue in pending:
                    if problems.get(cue.i, MISSING) == MISSING:
                        problems[cue.i] = REFUSED
            elif response.stop_reason in ("max_tokens", "length"):
                logger.info(
                    "answer cut off by the output limit; resuming from the first missing cue"
                )
            return len(valid)

        progress = await ask(request.model, user)
        while pending:
            # Resuming after an answer that stopped early (only missing cues, some progress) is
            # not a repair; re-asking for invalid or refused answers uses up one of
            # repair_attempts.
            resume = progress > 0 and all(problems.get(c.i, MISSING) == MISSING for c in pending)
            if not resume:
                if repairs_left == 0:
                    break
                repairs_left -= 1
            message = repair_message(request, pending, _problems(pending, problems), reference)
            progress = await ask(request.model, message)

        review = s.models.review
        if pending and review is not None and review != request.model:
            sub = request.model_copy(update={"cues": pending, "model": review})
            await ask(review, render(s.user_template, template_values(sub, pending, reference)))

        # A cue still answered without a gloss keeps its empty lit instead of failing the batch:
        # the verify stage asks the review model again and finally flags it needs_gloss.
        kept = [cue.i for cue in pending if cue.i in glossless]
        if kept:
            logger.info("cues %s still have no gloss; kept for the verify stage", kept)
            done.update((i, glossless[i]) for i in kept)
            pending = [cue for cue in pending if cue.i not in done]
        if pending:
            listed = _problems(pending, problems)
            invalid_only = all(
                problems.get(cue.i, MISSING) not in (MISSING, REFUSED) for cue in pending
            )
            detail = "; ".join(f"cue {p.i}: {p.message}" for p in listed[:5])
            raise TranslationError(
                f"cues {', '.join(str(c.i) for c in pending)} could not be translated ({detail})",
                code="validation_failed" if invalid_only else "translation_failed",
            )
        return BatchResult(
            cues=[done[cue.i] for cue in request.cues],
            usage=total_usage(spent),
            requests=requests,
            model=model,
            usage_by_model=spent,
        )

    async def review_batch(self, request: BatchRequest, *, checkpoint: CheckpointFn) -> BatchResult:
        """Re-translate cues with ``models.review`` (the translation model when unset); used by
        the pipeline's verify stage for cues that fail its checks."""
        s = self._settings
        model = s.models.review or s.models.translation
        return await self.translate_batch(
            request.model_copy(update={"model": model}), checkpoint=checkpoint
        )

    def _llm_request(self, ref: ModelRef, system: str, user: str) -> LlmRequest:
        s = self._settings
        return LlmRequest(
            model=ref.model,
            system=system,
            user=user,
            schema_name=SCHEMA_NAME,
            json_schema=TRANSLATION_SCHEMA,
            temperature=s.temperature,
            max_output_tokens=s.max_output_tokens,
            timeout_s=s.request_timeout_s,
        )


def add_usage(spent: list[ModelUsage], ref: ModelRef, usage: TokenUsage) -> None:
    """Add ``usage`` to the entry of ``ref`` in ``spent`` (appended on first use)."""
    for n, (seen, tokens) in enumerate(spent):
        if seen == ref:
            spent[n] = (seen, tokens + usage)
            return
    spent.append((ref, usage))


def total_usage(spent: Sequence[ModelUsage]) -> TokenUsage:
    return sum((usage for _, usage in spent), TokenUsage())


def _problems(cues: Sequence[TranslateCueInput], problems: Mapping[int, str]) -> list[CueProblem]:
    return [CueProblem(i=c.i, message=problems.get(c.i, MISSING)) for c in cues]


def validate_batch(
    data: Mapping[str, Any], request: BatchRequest
) -> tuple[list[TranslatedCue], list[CueProblem]]:
    """Validate a model answer: object with "cues"; each i in the request, no duplicates; tokens
    non-empty strings; 0 <= lit.token < len(tokens); gloss non-empty; lit non-empty when a token
    contains a letter (str.isalpha, any script; EMPTY_LIT, the problem carries the parsed cue);
    translit with len(tokens) items when request.translit (else coerced to null); vocalized
    likewise when want_vocalized; natural non-empty. Missing cues are problems. Valid cues come
    back in request order."""
    wanted = {cue.i for cue in request.cues}
    want_translit = request.translit is not None
    want_vocalized = request.translit is not None and request.translit.want_vocalized
    items = data.get("cues") if isinstance(data, Mapping) else None
    valid: dict[int, TranslatedCue] = {}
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
        result = _parse_item(item, want_translit, want_vocalized)
        if isinstance(result, str):
            problems.append(CueProblem(i=i, message=result))
        elif not result.lit and any(c.isalpha() for token in result.tokens for c in token):
            problems.append(CueProblem(i=i, message=EMPTY_LIT, cue=result))
        else:
            valid[i] = result
    problems.extend(CueProblem(i=c.i, message=MISSING) for c in request.cues if c.i not in seen)
    return [valid[c.i] for c in request.cues if c.i in valid], problems


def _parse_item(
    item: Mapping[str, Any], want_translit: bool, want_vocalized: bool
) -> TranslatedCue | str:
    """A validated cue, or the first problem found as a message."""
    tokens = item.get("tokens")
    if not _strings(tokens) or not tokens:
        return "tokens must be a non-empty list of non-empty strings"
    raw_lit = item.get("lit")
    if not isinstance(raw_lit, list):
        return "lit must be a list"
    lit: list[LitPair] = []
    for n, pair in enumerate(raw_lit):
        if isinstance(pair, Mapping):
            gloss, token = pair.get("gloss"), pair.get("token")
        elif isinstance(pair, list) and len(pair) == 2:
            gloss, token = pair
        else:
            return f"lit[{n}] must be an object with gloss and token"
        if not isinstance(gloss, str) or not gloss.strip():
            return f"lit[{n}].gloss is empty"
        if not isinstance(token, int) or isinstance(token, bool):
            return f"lit[{n}].token must be an integer"
        if not 0 <= token < len(tokens):
            return f"lit[{n}].token {token} is out of range ({len(tokens)} tokens)"
        lit.append(LitPair(gloss=gloss, token=token))
    per_token: dict[str, list[str] | None] = {}
    for key, wanted in (("translit", want_translit), ("vocalized", want_vocalized)):
        value = item.get(key)
        if not wanted:
            per_token[key] = None  # unrequested extras are dropped, not a reason to re-ask
        elif (
            not isinstance(value, list)
            or not _strings(value, allow_empty=True)
            or len(value) != len(tokens)
        ):
            return f"{key} must have one string per token ({len(tokens)})"
        else:
            per_token[key] = value
    natural = item.get("natural")
    if not isinstance(natural, str) or not natural.strip():
        return "natural is empty"
    notes = item.get("notes") or []
    if not _strings(notes, allow_empty=True):
        return "notes must be a list of strings"
    return TranslatedCue(
        i=item["i"],
        tokens=tokens,
        translit=per_token["translit"],
        vocalized=per_token["vocalized"],
        lit=lit,
        natural=natural,
        notes=notes,
    )


def _strings(value: Any, *, allow_empty: bool = False) -> bool:
    """A list of strings (non-blank unless ``allow_empty``)."""
    return isinstance(value, list) and all(
        isinstance(v, str) and (allow_empty or v.strip()) for v in value
    )

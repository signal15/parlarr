"""Transliteration schemes per language and the preview of a sample sentence, for the
learning-languages scheme picker and the Transliteration settings tab (02-contracts.md
sections 5 and 13)."""

import asyncio
import dataclasses
import unicodedata
from typing import Any, Self, cast

from fastapi import APIRouter
from pydantic import Field, model_validator

from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.errors import Conflict, UpstreamError, ValidationFailed
from parlarr.core.languages import Language, all_languages, get_language
from parlarr.core.models import CamelModel
from parlarr.core.scripts import needs_transliteration
from parlarr.jobs import costs
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.settings.service import get_service
from parlarr.translate.base import TranslationError
from parlarr.translate.batch import (
    BatchRequest,
    LlmTranslator,
    TranslateCueInput,
    TranslatedCue,
    TranslitSpec,
)
from parlarr.translate.cost import cost_microusd, find_price, refresh_local_server
from parlarr.transliterate import registry
from parlarr.transliterate.base import LLM_HINT, LLM_SCHEME

router = APIRouter(prefix="/transliteration", tags=["transliteration"], responses=ERROR_RESPONSES)


class LanguageSchemes(CamelModel):
    language: str
    name: str
    needs_transliteration: bool
    available: bool  # a library adapter is installed (False: none exists, or missing_extra)
    missing_extra: str | None
    default_scheme: str | None  # scheme id used when the learning language names none
    schemes: list[dict[str, Any]]  # SchemeInfo as JSON


@router.get("/schemes", response_model=list[LanguageSchemes])
async def list_schemes() -> list[LanguageSchemes]:
    """Every language with its transliteration schemes, default first; a language whose
    adapter's extra is missing offers only the LLM scheme."""
    found = []
    for lang in all_languages():
        availability = registry.availability(lang.code)
        schemes = registry.schemes_for(lang.code)
        found.append(
            LanguageSchemes(
                language=lang.code,
                name=lang.name,
                needs_transliteration=needs_transliteration(lang.script),
                available=availability.available,
                missing_extra=availability.missing_extra,
                default_scheme=registry.resolve_scheme(lang.code, None),
                schemes=[dataclasses.asdict(scheme) for scheme in schemes],
            )
        )
    return found


MAX_PREVIEW_TEXT = 300  # one subtitle line; the model call for vowels or llm.default is paid


class TranslitPreviewRequest(CamelModel):
    language: str
    scheme: str
    text: str = Field(min_length=1, max_length=MAX_PREVIEW_TEXT)
    vocalized: str | None = Field(None, max_length=MAX_PREVIEW_TEXT)  # the text with vowel marks

    @model_validator(mode="after")
    def _scheme_of_language(self) -> Self:
        language = get_language(self.language)
        if language is None:
            raise ValueError(f"unknown language {self.language!r}")
        offered = [scheme.id for scheme in registry.schemes_for(language.code)]
        if self.scheme not in offered:
            raise ValueError(
                f"{language.name} offers the schemes {', '.join(offered) or 'none'}, "
                f"not {self.scheme!r}"
            )
        self.language = language.code
        return self


class TranslitPreviewResponse(CamelModel):
    tokens: list[str]
    translit: list[str]


async def _nothing() -> None:
    return None


async def model_reading(language: Language, text: str, spec: TranslitSpec) -> TranslatedCue:
    """The translation model's tokens, line B and vocalised forms for one line: the same request
    a job sends for one cue. The spend goes to the cost ledger. The budgets apply as to a job: a
    used-up daily or monthly cap, or a model without a price while unknown prices pause jobs,
    refuses the call with the job's pause reason as the code."""
    service = get_service()
    settings = service.get_cached(TranslationSettings)
    ref = settings.models.translation
    await refresh_local_server(settings.openai_compatible.base_url)  # resolve off the loop
    price = find_price(settings, ref)
    # A preview is not a job: job id 0 has no job cap and spends next to nothing.
    decision = await costs.service.check(job_id=0, estimate_microusd=None if price is None else 0)
    if not decision.allowed:
        if decision.scope is None:
            raise Conflict(f"{ref.model} has no price in the price table", code="price_unknown")
        raise Conflict(
            f"The {decision.scope} translation budget of {decision.limit_usd} USD is used up",
            code=f"budget_{decision.scope}",
        )
    request = BatchRequest(
        source_language=language.code,
        target_language=service.get_cached(LanguagesSettings).native_language,
        cues=[TranslateCueInput(i=0, text=text)],
        context=[],
        reference=None,
        translit=spec,
        title=None,
        model=ref,
    )
    translator = LlmTranslator(settings)
    try:
        result = await translator.translate_batch(request, checkpoint=_nothing)
    except TranslationError as exc:
        if exc.code == "provider_not_configured":
            raise Conflict(str(exc), code=exc.code) from exc
        raise UpstreamError(str(exc)) from exc
    finally:
        await translator.aclose()
    # One row per model, as in a job (issue #171): the in-batch review-model fallback is billed
    # under ``review`` at the review model's own price.
    for model, usage in result.usage_by_model or [(ref, result.usage)]:
        model_price = find_price(settings, model)
        await costs.service.record(
            costs.UsageEntry(
                job_id=None,
                task="translation" if model == ref else "review",
                provider=model.provider,
                model=model.model,
                usage=usage,
                cost_microusd=None if model_price is None else cost_microusd(usage, model_price),
            )
        )
    return result.cues[0]


def _marked(text: str) -> bool:
    """The text is already vocalised: a stress mark (U+0301) for Cyrillic, which marks one vowel
    per word, or harakat or niqqud on at least half the letters. A few marks, such as the tanwin
    of everyday Arabic (شكرًا جزيلًا), still leave the vowels to restore."""
    letters = sum(unicodedata.category(char).startswith("L") for char in text)
    marks = sum(unicodedata.category(char) == "Mn" for char in text)
    return "\u0301" in text or 0 < letters <= 2 * marks


@router.post("/preview", response_model=TranslitPreviewResponse)
async def preview_transliteration(body: TranslitPreviewRequest) -> TranslitPreviewResponse:
    """Line B of a sample sentence in a scheme, as the library writes it. The translation model
    is asked only when the library cannot do it alone: for ``llm.default``, and for Arabic and
    Hebrew text without vowel marks when ``vowelRestoration`` is ``llm`` (Cyrillic likewise for
    stress marks). ``vocalized`` supplies the marked text instead."""
    language = cast(Language, get_language(body.language))  # checked by the request model
    adapter = registry.get(language.code)
    if adapter is None or body.scheme == LLM_SCHEME.id:
        spec = TranslitSpec(scheme=body.scheme, instructions=LLM_HINT,
                            want_vocalized=False)  # fmt: skip
        cue = await model_reading(language, body.text, spec)
        return TranslitPreviewResponse(tokens=cue.tokens, translit=cue.translit or [])
    settings = get_service().get_cached(TransliterationSettings)
    tokens = await asyncio.to_thread(adapter.tokenize, body.text)
    vocalized: list[str] | None = None
    if body.vocalized is not None:
        vocalized = await asyncio.to_thread(adapter.tokenize, body.vocalized)
        if len(vocalized) != len(tokens):
            raise ValidationFailed(f"vocalized has {len(vocalized)} words, text has {len(tokens)}")
    elif adapter.wants_vocalized(body.scheme, settings) and not _marked(body.text):
        spec = TranslitSpec(
            scheme=body.scheme, instructions=adapter.prompt_hint(body.scheme), want_vocalized=True
        )
        cue = await model_reading(language, body.text, spec)
        tokens, vocalized = cue.tokens, cue.vocalized
    translit = await asyncio.to_thread(
        adapter.transliterate,
        tokens,
        language=language.code,
        scheme=body.scheme,
        vocalized=vocalized,
    )
    return TranslitPreviewResponse(tokens=tokens, translit=translit)

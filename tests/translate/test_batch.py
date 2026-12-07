"""LlmTranslator against the served Anthropic and OpenAI-compatible mocks (acceptance 1-5)."""

from __future__ import annotations

import logging
from typing import Literal

import pytest

from parlarr.core.health import CheckResult
from parlarr.settings.sections.translation import ModelRef, TranslationSettings
from parlarr.translate.base import LlmRequest, LlmResponse, TokenUsage
from parlarr.translate.batch import (
    EMPTY_LIT,
    BatchRequest,
    BatchResult,
    ContextCue,
    LlmTranslator,
    ReferenceLine,
    TranslateCueInput,
    TranslationError,
    TranslitSpec,
)
from tests.corpus import by_text, lines
from tests.mocks.llm_responder import LlmMockServer, request_cues
from tests.translate.helpers import (
    CHAT,
    CLAUDE,
    REVIEW_USAGE,
    TASK_USAGE,
    InvalidUntilReview,
    batch,
    no_checkpoint,
)

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

REVIEW = ModelRef(provider="anthropic", model="claude-test-review")


async def run(settings: TranslationSettings, request: BatchRequest) -> BatchResult:
    translator = LlmTranslator(settings)
    try:
        return await translator.translate_batch(request, checkpoint=no_checkpoint)
    finally:
        await translator.aclose()


def sent_cue_ids(mock: LlmMockServer, path: str) -> list[list[int]]:
    """The cue indices of every request, read from the user message as the responder does."""
    ids = []
    for call in mock.calls_to("POST", path):
        body = call.json()
        turns = body["messages"]
        user = turns[-1]["content"]
        ids.append([cue["i"] for cue in request_cues(user if isinstance(user, str) else "")])
    return ids


def check_complete(request: BatchRequest, result: BatchResult) -> None:
    assert [cue.i for cue in result.cues] == [cue.i for cue in request.cues]
    for cue, source in zip(result.cues, request.cues, strict=True):
        line = by_text("fr")[source.text]
        assert cue.tokens == line["tokens"]
        assert [(p.gloss, p.token) for p in cue.lit] == [tuple(p) for p in line["lit"]]
        assert cue.natural == line["natural"]


async def test_anthropic_translates_30_cue_batch(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    request = batch(30)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert result.requests == 1
    assert result.model == "claude-test-model"
    assert result.usage.input_tokens > 0 and result.usage.output_tokens > 0
    assert anthropic_mock.models == ["claude-test-model"]


@pytest.mark.parametrize("mode", ["json_schema", "tools", "prompt"])
async def test_openai_compatible_translates_30_cue_batch_in_each_mode(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer, mode: str
) -> None:
    translation_settings.openai_compatible.structured_output = mode
    request = batch(30, model=CHAT)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert result.requests == 1
    body = openai_mock.calls_to("POST", "/v1/chat/completions")[0].json()
    assert ("response_format" in body) == (mode == "json_schema")
    assert ("tools" in body) == (mode == "tools")


async def test_lesson7_resume_from_first_missing_cue(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    anthropic_mock.missing = set(range(18, 31))
    request = batch(30)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert result.requests == 2
    assert sent_cue_ids(anthropic_mock, "/v1/messages") == [list(range(1, 31)), list(range(18, 31))]


@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_answer_cut_off_by_output_limit_resumes_after_kept_prefix(
    translation_settings: TranslationSettings,
    anthropic_mock: LlmMockServer,
    openai_mock: LlmMockServer,
    provider: str,
) -> None:
    mock, path = (
        (anthropic_mock, "/v1/messages")
        if provider == "anthropic"
        else (openai_mock, "/v1/chat/completions")
    )
    mock.truncate_after = 17
    translation_settings.repair_attempts = 0  # resuming a cut-off answer is not a repair
    request = batch(30, model=CLAUDE if provider == "anthropic" else CHAT)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert sent_cue_ids(mock, path) == [list(range(1, 31)), list(range(18, 31))]


async def test_lesson6_invalid_gloss_index_rejected_or_repaired(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    # Repaired: the first answer for cue 5 points a gloss past its last token.
    anthropic_mock.bad_lit = {5}
    request = batch(10)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert sent_cue_ids(anthropic_mock, "/v1/messages") == [list(range(1, 11)), [5]]
    repair = anthropic_mock.calls_to("POST", "/v1/messages")[1].json()["messages"][0]["content"]
    assert "- cue 5: lit[7].token 8 is out of range (7 tokens)" in repair

    # Rejected: never valid, so the batch fails instead of writing the cue.
    anthropic_mock.reset()
    anthropic_mock.always_invalid = {5}
    with pytest.raises(TranslationError) as caught:
        await run(translation_settings, batch(10))
    assert caught.value.code == "validation_failed"
    assert caught.value.retryable is False
    assert "cues 5 " in str(caught.value) and "out of range" in str(caught.value)
    assert len(anthropic_mock.calls) == 1 + translation_settings.repair_attempts


async def test_cue_without_a_gloss_is_repaired_or_kept_for_the_verify_stage(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    # Repaired: the first answer for cue 5 has an empty lit although its tokens are words.
    anthropic_mock.no_gloss = {5: 1}
    request = batch(10)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert sent_cue_ids(anthropic_mock, "/v1/messages") == [list(range(1, 11)), [5]]
    repair = anthropic_mock.calls_to("POST", "/v1/messages")[1].json()["messages"][0]["content"]
    assert f"- cue 5: {EMPTY_LIT}" in repair

    # Kept: still no gloss after the repair requests and the review model. The batch completes
    # with the cue's empty lit; the verify stage asks again and flags it.
    anthropic_mock.reset()
    translation_settings.models.review = REVIEW
    anthropic_mock.no_gloss = {5: 99}
    result = await run(translation_settings, batch(10))
    assert [cue.i for cue in result.cues] == list(range(1, 11))
    assert result.cues[4].lit == [] and result.cues[4].natural
    assert all(cue.lit for cue in result.cues if cue.i != 5)
    assert len(anthropic_mock.models) == 1 + translation_settings.repair_attempts + 1


async def test_review_model_retries_cues_that_still_fail(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    translation_settings.repair_attempts = 0
    translation_settings.models.review = REVIEW
    anthropic_mock.bad_lit = {3}
    request = batch(6)
    result = await run(translation_settings, request)
    check_complete(request, result)
    assert anthropic_mock.models == ["claude-test-model", "claude-test-review"]
    assert sent_cue_ids(anthropic_mock, "/v1/messages")[1] == [3]
    assert result.requests == 2
    assert [ref for ref, _ in result.usage_by_model] == [request.model, REVIEW]
    assert result.usage == result.usage_by_model[0][1] + result.usage_by_model[1][1]


async def test_review_fallback_tokens_are_reported_under_the_review_model(
    translation_settings: TranslationSettings,
) -> None:
    """Issue #171: the task model answers invalid JSON until its repairs run out; the review
    model's tokens are its own entry, not added to the translation model's."""
    translation_settings.models.review = REVIEW
    provider = InvalidUntilReview()
    translator = LlmTranslator(translation_settings, {"anthropic": provider})
    request = batch(3)
    result = await translator.translate_batch(request, checkpoint=no_checkpoint)
    check_complete(request, result)
    tries = 1 + translation_settings.repair_attempts
    assert provider.models == [CLAUDE.model] * tries + [REVIEW.model]
    task_usage = TokenUsage(
        input_tokens=TASK_USAGE.input_tokens * tries,
        output_tokens=TASK_USAGE.output_tokens * tries,
    )
    assert result.usage_by_model == [(CLAUDE, task_usage), (REVIEW, REVIEW_USAGE)]
    assert result.usage == task_usage + REVIEW_USAGE
    assert result.requests == tries + 1
    # The split survives the batch file (written as JSON, read back on resume).
    assert BatchResult.model_validate_json(result.model_dump_json()) == result
    # Batch files written before the field existed still load.
    legacy = result.model_dump(mode="json")
    del legacy["usageByModel"]
    assert BatchResult.model_validate(legacy).usage_by_model == []


async def test_unrepairable_cue_fails_after_review_model(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    translation_settings.models.review = REVIEW
    anthropic_mock.always_invalid = {2}
    with pytest.raises(TranslationError, match="cues 2 "):
        await run(translation_settings, batch(4))
    assert anthropic_mock.models[-1] == "claude-test-review"
    assert len(anthropic_mock.models) == 1 + translation_settings.repair_attempts + 1


async def test_cue_never_answered_fails_with_translation_failed(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    translation_settings.repair_attempts = 1
    anthropic_mock.truncate_after = 0  # every answer is empty
    with pytest.raises(TranslationError) as caught:
        await run(translation_settings, batch(2))
    assert caught.value.code == "translation_failed"
    assert str(caught.value).startswith("cues 1, 2 could not be translated (cue 1: missing")
    assert len(anthropic_mock.calls) == 2


async def test_review_batch_uses_the_review_model(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    translation_settings.models.review = REVIEW
    translator = LlmTranslator(translation_settings)
    try:
        result = await translator.review_batch(batch(3), checkpoint=no_checkpoint)
    finally:
        await translator.aclose()
    assert anthropic_mock.models == ["claude-test-review"]
    assert len(result.cues) == 3


async def test_lesson4_source_fix_recorded_in_notes(
    translation_settings: TranslationSettings,
) -> None:
    fixed = next(line for line in lines("fr") if line["id"] == "fr-006")
    request = batch(1).model_copy(update={"cues": [TranslateCueInput(i=7, text=fixed["text"])]})
    result = await run(translation_settings, request)
    cue = result.cues[0]
    assert cue.notes == ["apartement → appartement (typo)"]
    assert "appartement." in cue.tokens
    # The original text stays available next to the fixed tokens.
    assert request.cues[0].text == "Il fait trop froid dans cet apartement."
    assert " ".join(cue.tokens) != request.cues[0].text


@pytest.mark.parametrize("reference_mode", [False, True])
async def test_reference_lines_sent_only_in_reference_mode(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer, reference_mode: bool
) -> None:
    translation_settings.reference_mode = reference_mode
    native = "Invented native reference line about a blue bicycle"
    request = batch(3, reference=[ReferenceLine(start_ms=0, end_ms=2000, text=native)])
    await run(translation_settings, request)
    body = anthropic_mock.calls[0].body.decode()
    assert (native in body) is reference_mode
    assert ("Reference: existing native-language subtitles" in body) is reference_mode


async def test_context_cues_are_sent_read_only(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    context = [ContextCue(i=0, text="Invented earlier line.", natural="An earlier line.")]
    request = batch(2, context=context)
    result = await run(translation_settings, request)
    user = anthropic_mock.calls[0].json()["messages"][0]["content"]
    assert '[{"i": 0, "text": "Invented earlier line.", "natural": "An earlier line."}]' in user
    assert [cue.i for cue in result.cues] == [1, 2]


@pytest.mark.parametrize(("language", "vocalized"), [("ru", False), ("ar", True)])
async def test_translit_and_vocalized_filled_when_requested(
    translation_settings: TranslationSettings, language: str, vocalized: bool
) -> None:
    spec = TranslitSpec(
        scheme="test", instructions="Use the test scheme.", want_vocalized=vocalized
    )
    request = batch(4, language=language, translit=spec)
    result = await run(translation_settings, request)
    for cue in result.cues:
        assert cue.translit is not None and len(cue.translit) == len(cue.tokens)
        assert (cue.vocalized is not None) is vocalized
        if cue.vocalized is not None:
            assert len(cue.vocalized) == len(cue.tokens)


async def test_translit_not_requested_is_null(translation_settings: TranslationSettings) -> None:
    result = await run(translation_settings, batch(2, language="ru"))
    assert all(cue.translit is None and cue.vocalized is None for cue in result.cues)


async def test_checkpoint_runs_before_every_request(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    anthropic_mock.missing = {2}
    calls = 0

    async def checkpoint() -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("job cancelled")

    translator = LlmTranslator(translation_settings)
    try:
        with pytest.raises(RuntimeError, match="job cancelled"):
            await translator.translate_batch(batch(3), checkpoint=checkpoint)
    finally:
        await translator.aclose()
    assert len(anthropic_mock.calls) == 1


async def test_prompt_cache_usage_counted_across_batches(
    translation_settings: TranslationSettings,
) -> None:
    translator = LlmTranslator(translation_settings)
    try:
        first = await translator.translate_batch(batch(5), checkpoint=no_checkpoint)
        second = await translator.translate_batch(batch(5, first=6), checkpoint=no_checkpoint)
    finally:
        await translator.aclose()
    assert first.usage.cache_write_tokens > 0 and first.usage.cached_input_tokens == 0
    assert second.usage.cached_input_tokens == first.usage.cache_write_tokens
    assert second.usage.cache_write_tokens == 0
    assert second.usage.input_tokens > second.usage.cached_input_tokens


HOSTILE_MODEL = "evil\nFORGED log line"


class RefusingProvider:
    """A provider whose every answer is withheld with ``stop`` as the stop reason."""

    name: Literal["anthropic", "openai_compatible"] = "anthropic"

    def __init__(self, stop: str) -> None:
        self.stop = stop
        self.models: list[str] = []

    async def complete_json(self, request: LlmRequest) -> LlmResponse:
        self.models.append(request.model)
        return LlmResponse(
            data=None, text="", usage=TokenUsage(), model=HOSTILE_MODEL, stop_reason=self.stop
        )

    async def check(self, model: str) -> CheckResult:
        return CheckResult(ok=True, message="fake")

    async def aclose(self) -> None:
        return None


@pytest.mark.parametrize("stop", ["refusal", "content_filter"])
async def test_refusal_is_named_in_the_error(
    translation_settings: TranslationSettings, caplog: pytest.LogCaptureFixture, stop: str
) -> None:
    translation_settings.models.review = REVIEW
    provider = RefusingProvider(stop)
    translator = LlmTranslator(translation_settings, {"anthropic": provider})
    with pytest.raises(TranslationError) as caught:
        await translator.translate_batch(batch(2), checkpoint=no_checkpoint)
    assert caught.value.code == "translation_failed"
    assert "cue 1: the model declined to answer (refusal)" in str(caught.value)
    # A refusal uses up repair attempts, then the review model gets one try.
    assert len(provider.models) == 1 + translation_settings.repair_attempts + 1
    assert provider.models[-1] == REVIEW.model
    refusals = [r for r in caplog.records if r.levelno == logging.WARNING and stop in r.message]
    assert len(refusals) == len(provider.models)
    assert "FORGED" not in caplog.text  # the provider-reported id is never logged

"""Hybrid fusion (02-contracts.md section 4.7): schema, validation, prompts, the batch protocol
against the served LLM mocks and the HybridConfig templates (lessons 4 and 5)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from parlarr.core.health import CheckResult
from parlarr.settings.sections.sources import (
    FUSION_TEMPLATE_VARIABLES,
    HybridConfig,
    SourcesSettings,
)
from parlarr.settings.sections.translation import ModelRef, TranslationSettings
from parlarr.translate import fusion
from parlarr.translate.base import LlmRequest, LlmResponse, TokenUsage, TranslationError
from parlarr.translate.fusion import (
    FUSION_SCHEMA,
    FusionCueInput,
    FusionRequest,
    LlmFuser,
    estimate_remaining_microusd,
    validate_fusion,
)
from tests.mocks import llm_anthropic, llm_openai
from tests.mocks.llm_responder import LlmMockServer, fusion_cues
from tests.translate.helpers import (
    CHAT,
    CLAUDE,
    REVIEW_USAGE,
    TASK_USAGE,
    InvalidUntilReview,
    no_checkpoint,
)

pytestmark = pytest.mark.anyio

REVIEW = ModelRef(provider="anthropic", model="claude-test-review")
# Invented dialogue: Whisper mishears the name and the slang; the subtitle has a speaker dash.
CUES = [
    FusionCueInput(
        i=3, subtitle="Salut Margaux, t'as vu mon vélo ?", whisper="Salut Margot ta vu mon vélo"
    ),
    FusionCueInput(i=4, subtitle="- C'est ouf !\n- Grave.", whisper="c'est ouf grave"),
    FusionCueInput(i=5, subtitle="Yanis, arrête.", whisper=""),
]


def request(cues: list[FusionCueInput] = CUES, model: ModelRef = CLAUDE) -> FusionRequest:
    hybrid = HybridConfig()
    return FusionRequest(
        source_language="fr",
        cues=cues,
        title="Invented Film (2021)",
        model=model,
        system_template=hybrid.system_template,
        user_template=hybrid.user_template,
    )


async def fuse(settings: TranslationSettings, req: FusionRequest) -> fusion.FusionResult:
    fuser = LlmFuser(settings)
    try:
        return await fuser.fuse_batch(req, checkpoint=no_checkpoint)
    finally:
        await fuser.aclose()


def user_messages(mock: LlmMockServer) -> list[str]:
    return [
        llm_anthropic._text(call.json()["messages"][-1]["content"])
        for call in mock.calls_to("POST", "/v1/messages")
    ]


# --- schema and validation ---


def test_fusion_schema_is_strict() -> None:
    item = FUSION_SCHEMA["properties"]["cues"]["items"]
    assert FUSION_SCHEMA["additionalProperties"] is False and item["additionalProperties"] is False
    assert item["required"] == ["i", "text", "notes"]
    assert set(item["properties"]) == {"i", "text", "notes"}


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        pytest.param({"i": 3, "text": "  ", "notes": []}, "text is empty", id="blank"),
        pytest.param({"i": 3, "text": 7, "notes": []}, "text is empty", id="not-text"),
        pytest.param({"i": 3, "text": "Salut", "notes": [1]}, "notes must be", id="notes"),
        pytest.param({"i": 9, "text": "Salut", "notes": []}, "was not requested", id="unknown"),
    ],
)
def test_validation_reports_each_problem(answer: dict[str, Any], problem: str) -> None:
    valid, problems = validate_fusion({"cues": [answer]}, CUES[:1])
    assert valid == []
    assert any(p.message.startswith(problem) for p in problems)


def test_validation_keeps_valid_cues_in_request_order_and_reports_missing_and_duplicates() -> None:
    answer = {
        "cues": [
            {"i": 5, "text": " Yanis, arrête. ", "notes": None},
            {"i": True, "text": "unattributable"},
            {"i": 4, "text": "a", "notes": []},
            {"i": 4, "text": "b", "notes": []},
            "garbage",
        ]
    }
    valid, problems = validate_fusion(answer, CUES)
    assert [(c.i, c.text, c.notes) for c in valid] == [(5, "Yanis, arrête.", [])]
    assert {(p.i, p.message) for p in problems} == {
        (4, "appears more than once"),
        (3, "missing from the answer"),
    }
    assert validate_fusion({"nothing": []}, CUES[:1])[1][0].message == "missing from the answer"


# --- prompts ---


def test_prompt_carries_both_texts_per_cue_and_the_rules() -> None:
    req = request()
    values = fusion.template_values(req, req.cues)
    system = fusion.render(req.system_template, values)
    user = fusion.render(req.user_template, values)
    assert "French" in system
    for rule in ("Whisper's wording", "names", "slang", "speaker", "dashes"):
        assert rule in system, rule
    parsed = fusion_cues(user)
    assert parsed == [{"i": c.i, "subtitle": c.subtitle, "whisper": c.whisper} for c in CUES]
    assert user.startswith("Title: Invented Film (2021)\nCombine these 3 cues:\n")
    assert json.loads(values["schema_json"]) == FUSION_SCHEMA


def test_default_templates_render_cleanly_without_a_title() -> None:
    """Issue #9: a file outside the library sends no title, and no "Title:" line is left."""
    req = request().model_copy(update={"title": None})
    values = fusion.template_values(req, req.cues)
    system = fusion.render(req.system_template, values)
    user = fusion.render(req.user_template, values)
    assert "cover the same moment:" in system
    assert user.startswith("Combine these 3 cues:\n")
    for text in (system, user):
        assert "Title" not in text and "unknown title" not in text


def test_default_templates_use_only_fusion_variables() -> None:
    hybrid = HybridConfig()
    assert hybrid.system_template == fusion.DEFAULT_SYSTEM
    assert hybrid.user_template == fusion.DEFAULT_USER
    values = fusion.template_values(request(), CUES)
    assert set(values) == set(FUSION_TEMPLATE_VARIABLES)


@pytest.mark.parametrize(
    ("field", "template", "message"),
    [
        ("user_template", "Cues: $cues", "unknown placeholder $cues"),
        ("user_template", "No cues here", "must contain $cues_json"),
        ("system_template", "Costs $5", "write a literal dollar sign as $$"),
        ("system_template", "Translate into $target_language_name", "unknown placeholder"),
    ],
)
def test_template_validation(field: str, template: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message.replace("$", r"\$")):
        HybridConfig.model_validate({field: template})


def test_hybrid_section_defaults_and_round_trip() -> None:
    settings = SourcesSettings()
    assert settings.hybrid == HybridConfig(min_confidence=0.75, max_offset_ms=1500, batch_size=40)
    data = settings.model_dump(mode="json", by_alias=True)
    assert {"minConfidence", "maxOffsetMs", "batchSize", "systemTemplate", "userTemplate"} <= set(
        data["hybrid"]
    )
    data["hybrid"]["minConfidence"] = 0.5
    assert SourcesSettings.model_validate(data).hybrid.min_confidence == 0.5
    schema = SourcesSettings.model_json_schema(by_alias=True)
    assert schema["properties"]["hybrid"]["x-group"] == "Hybrid"
    hybrid = schema["$defs"]["HybridConfig"]["properties"]
    assert hybrid["systemTemplate"]["x-widget"] == "prompt"
    assert hybrid["maxOffsetMs"]["x-unit"] == "ms"
    with pytest.raises(ValidationError):
        HybridConfig(min_confidence=1.5)


# --- batch protocol against the served mocks ---


@pytest.mark.integration
async def test_lesson4_fusion_takes_names_from_subtitles(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    """The model gets both texts per cue and answers with the subtitle's spelling."""
    result = await fuse(translation_settings, request())
    assert [c.text for c in result.cues] == [c.subtitle for c in CUES]
    assert result.cues[0].notes == [
        "Salut Margot ta vu mon vélo → Salut Margaux, t'as vu mon vélo ? (subtitle)"
    ]
    (user,) = user_messages(anthropic_mock)
    assert "Margaux" in user and "Margot" in user
    assert result.requests == 1 and result.usage.input_tokens > 0
    assert anthropic_mock.models == [CLAUDE.model]


@pytest.mark.integration
async def test_prefer_whisper_and_the_openai_compatible_provider(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    openai_mock.prefer_whisper = {3}
    result = await fuse(translation_settings, request(model=CHAT))
    assert result.cues[0].text == CUES[0].whisper
    assert result.cues[2].text == CUES[2].subtitle  # nothing heard: the subtitle stays
    schema_names = [
        call.json()["response_format"]["json_schema"]["name"]
        for call in openai_mock.calls_to("POST", "/v1/chat/completions")
    ]
    assert schema_names == [fusion.SCHEMA_NAME]
    assert llm_openai.MODEL_ID in openai_mock.models


@pytest.mark.integration
async def test_missing_cue_resumes_without_a_repair_and_truncation_resumes(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    settings = translation_settings.model_copy(update={"repair_attempts": 0})
    anthropic_mock.truncate_after = 2
    result = await fuse(settings, request())
    assert [c.i for c in result.cues] == [3, 4, 5]
    requested = [[c["i"] for c in fusion_cues(u)] for u in user_messages(anthropic_mock)]
    assert requested == [[3, 4, 5], [5]]  # the second request lists only the missing cue
    assert "missing from the answer" in user_messages(anthropic_mock)[1]
    assert result.requests == 2


@pytest.mark.integration
async def test_review_fallback_tokens_are_reported_under_the_review_model(
    translation_settings: TranslationSettings,
) -> None:
    """Issue #171: the fusion model answers invalid JSON until its repairs run out; the review
    model's tokens are its own entry, not added to the fusion model's."""
    settings = translation_settings.model_copy(update={"repair_attempts": 1})
    settings.models.review = REVIEW
    provider = InvalidUntilReview()
    fuser = LlmFuser(settings, providers={"anthropic": provider})
    result = await fuser.fuse_batch(request(), checkpoint=no_checkpoint)
    assert [(c.i, c.text) for c in result.cues] == [(c.i, c.subtitle) for c in CUES]
    assert provider.models == [CLAUDE.model, CLAUDE.model, REVIEW.model]
    task_usage = TASK_USAGE + TASK_USAGE
    assert result.usage_by_model == [(CLAUDE, task_usage), (REVIEW, REVIEW_USAGE)]
    assert result.usage == task_usage + REVIEW_USAGE
    assert fusion.FusionResult.model_validate_json(result.model_dump_json()) == result
    legacy = result.model_dump(mode="json")
    del legacy["usageByModel"]
    assert fusion.FusionResult.model_validate(legacy).usage_by_model == []


@pytest.mark.integration
async def test_review_model_retries_and_unresolved_cues_fail(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    anthropic_mock.missing = {4}
    settings = translation_settings.model_copy(update={"repair_attempts": 0})
    settings.models.review = REVIEW
    result = await fuse(settings, request())  # first answer lacks cue 4: resumed
    assert [c.i for c in result.cues] == [3, 4, 5]

    class Silent:
        name = "anthropic"

        def __init__(self, answer: list[dict[str, Any]]) -> None:
            self.models: list[str] = []
            self.answer = answer

        async def complete_json(self, req: LlmRequest) -> LlmResponse:
            self.models.append(req.model)
            assert req.schema_name == fusion.SCHEMA_NAME and req.json_schema == FUSION_SCHEMA
            return LlmResponse(
                data={"cues": self.answer},
                text="",
                usage=TokenUsage(input_tokens=5, output_tokens=1),
                model=req.model,
                stop_reason="end_turn",
            )

        async def check(self, model: str) -> CheckResult:
            raise NotImplementedError

        async def aclose(self) -> None:
            return None

    silent = Silent([{"i": 3, "text": "", "notes": []}])
    fuser = LlmFuser(settings, providers={"anthropic": silent})
    with pytest.raises(TranslationError, match=r"cues 3, 4, 5 could not be fused") as caught:
        await fuser.fuse_batch(request(), checkpoint=no_checkpoint)
    assert "cue 3: text is empty" in str(caught.value)
    assert caught.value.code == "translation_failed"  # cues 4 and 5 are missing
    assert silent.models == [CLAUDE.model, REVIEW.model]  # no repairs left, then the review model

    # Every cue answered but none valid: validation_failed, as in translate_batch (D-A17).
    invalid = Silent([{"i": i, "text": "", "notes": []} for i in (3, 4, 5)])
    fuser = LlmFuser(settings, providers={"anthropic": invalid})
    with pytest.raises(TranslationError, match=r"cues 3, 4, 5 could not be fused") as caught:
        await fuser.fuse_batch(request(), checkpoint=no_checkpoint)
    assert caught.value.code == "validation_failed"


@pytest.mark.integration
async def test_refusal_is_reported(translation_settings: TranslationSettings) -> None:
    class Refuses:
        name = "anthropic"

        async def complete_json(self, req: LlmRequest) -> LlmResponse:
            return LlmResponse(
                data=None, text="", usage=TokenUsage(), model=req.model, stop_reason="refusal"
            )

        async def check(self, model: str) -> CheckResult:
            raise NotImplementedError

        async def aclose(self) -> None:
            return None

    fuser = LlmFuser(translation_settings, providers={"anthropic": Refuses()})
    with pytest.raises(TranslationError, match="declined to answer"):
        await fuser.fuse_batch(request(CUES[:1]), checkpoint=no_checkpoint)


# --- cost estimate for the budget check ---


def test_remaining_estimate_uses_the_fusion_model_price(
    translation_settings: TranslationSettings,
) -> None:
    hybrid = HybridConfig()
    full = estimate_remaining_microusd(
        CUES * 20,
        batch_size=40,
        settings=translation_settings,
        system_template=hybrid.system_template,
        ref=CLAUDE,
    )
    half = estimate_remaining_microusd(
        CUES * 10,
        batch_size=40,
        settings=translation_settings,
        system_template=hybrid.system_template,
        ref=CLAUDE,
    )
    assert full is not None and half is not None and full > half > 0
    unknown = ModelRef(provider="anthropic", model="no-such-model")
    assert (
        estimate_remaining_microusd(
            [], batch_size=40, settings=translation_settings, system_template="", ref=CLAUDE
        )
        == 0
    )
    assert (
        estimate_remaining_microusd(
            CUES, batch_size=40, settings=translation_settings, system_template="", ref=unknown
        )
        is None
    )

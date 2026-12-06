"""Builders shared by the translate tests (invented corpus text only)."""

from __future__ import annotations

from typing import Any, Literal

from parlarr.core.health import CheckResult
from parlarr.settings.sections.translation import ModelRef
from parlarr.translate.base import LlmRequest, LlmResponse, TokenUsage
from parlarr.translate.batch import BatchRequest, TranslateCueInput
from parlarr.translate.fusion import SCHEMA_NAME as FUSION_SCHEMA_NAME
from tests.corpus import lines
from tests.mocks.llm_responder import fusion_cues, request_cues, translate

CLAUDE = ModelRef(provider="anthropic", model="claude-test-model")
CHAT = ModelRef(provider="openai_compatible", model="test-chat-model")
REVIEW = ModelRef(provider="anthropic", model="claude-test-review")
# The tokens of every InvalidUntilReview answer, by who answers.
TASK_USAGE = TokenUsage(input_tokens=1000, output_tokens=200)
REVIEW_USAGE = TokenUsage(input_tokens=400, output_tokens=300)


class InvalidUntilReview:
    """A provider whose answers from every model but the review model are invalid JSON; the
    review model answers every requested cue correctly (translation and fusion schemas), with
    line B and vowels when the prompt asks for them."""

    name: Literal["anthropic", "openai_compatible"] = "anthropic"

    def __init__(self) -> None:
        self.models: list[str] = []

    async def complete_json(self, request: LlmRequest) -> LlmResponse:
        self.models.append(request.model)
        if request.model != REVIEW.model:
            return LlmResponse(
                data=None, text='{"cues": [{"i": ', usage=TASK_USAGE, model=request.model,
                stop_reason="end_turn",
            )  # fmt: skip
        if request.schema_name == FUSION_SCHEMA_NAME:
            cues = [
                {"i": c["i"], "text": c["subtitle"], "notes": []} for c in fusion_cues(request.user)
            ]
        else:
            prompt = f"{request.system}\n{request.user}"  # as the LLM mock reads the prompt
            wants = {
                "translit": "Fill `translit`" in prompt,
                "vocalized": "Fill `vocalized`" in prompt,
            }
            cues = [
                {"i": c["i"], **translate(c["text"], **wants)} for c in request_cues(request.user)
            ]
        return LlmResponse(
            data={"cues": cues}, text="", usage=REVIEW_USAGE, model=request.model,
            stop_reason="end_turn",
        )  # fmt: skip

    async def check(self, model: str) -> CheckResult:
        return CheckResult(ok=True, message="fake")

    async def aclose(self) -> None:
        return None


def batch(
    count: int = 30, *, language: str = "fr", first: int = 1, model: ModelRef = CLAUDE, **extra: Any
) -> BatchRequest:
    """``count`` cues numbered from ``first``, cycling through the corpus lines of ``language``."""
    corpus = lines(language)
    cues = [
        TranslateCueInput(i=first + n, text=corpus[n % len(corpus)]["text"]) for n in range(count)
    ]
    fields: dict[str, Any] = {
        "source_language": language,
        "target_language": "en",
        "cues": cues,
        "context": [],
        "reference": None,
        "translit": None,
        "title": "Invented Film (2021)",
        "model": model,
    }
    return BatchRequest(**(fields | extra))


async def no_checkpoint() -> None:
    return None

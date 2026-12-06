"""Shared provider helpers: JSON extraction, Retry-After parsing, retry loop, usage sums."""

from __future__ import annotations

import math

import pytest

from parlarr.translate import base as base_module
from parlarr.translate.base import (
    TokenUsage,
    TransientError,
    TranslationError,
    parse_json_object,
    with_retries,
)

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param('{"cues": []}', {"cues": []}, id="plain"),
        pytest.param('Here you go:\n```json\n{"cues": [1]}\n```', {"cues": [1]}, id="fenced"),
        pytest.param('{"a": {"b": "}"}} trailing words', {"a": {"b": "}"}}, id="trailing"),
        pytest.param("no json here", None, id="none"),
        pytest.param("[1, 2]", None, id="array"),
        pytest.param(
            '{"cues": [{"i": 1, "tokens": ["a"]}, {"i": 2, "tokens": ["b"]}, {"i": 3, "tok',
            {"cues": [{"i": 1, "tokens": ["a"]}, {"i": 2, "tokens": ["b"]}]},
            id="cut-off-keeps-complete-cues",
        ),
        pytest.param('{"cues": [', {"cues": []}, id="cut-off-before-first-cue"),
        pytest.param('{"other": [1, 2', None, id="cut-off-without-cues"),
        pytest.param('{"i": ' + "9" * 5000 + "}", None, id="integer-over-digit-limit"),
        pytest.param(
            '{"cues": [{"i": 1}, {"i": ' + "9" * 5000 + "}]}",
            {"cues": [{"i": 1}]},
            id="integer-over-digit-limit-in-a-cue",
        ),
    ],
)
def test_parse_json_object(text: str, expected: object) -> None:
    assert parse_json_object(text) == expected


def test_token_usage_rejects_negative_counts() -> None:
    with pytest.raises(ValueError, match="greater than or equal to 0"):
        TokenUsage(output_tokens=-1)


def test_token_usage_adds_up() -> None:
    total = TokenUsage(input_tokens=10, output_tokens=2, cached_input_tokens=4) + TokenUsage(
        input_tokens=1, output_tokens=1, cache_write_tokens=7
    )
    assert total == TokenUsage(
        input_tokens=11, output_tokens=3, cached_input_tokens=4, cache_write_tokens=7
    )
    assert total.model_dump() == {
        "inputTokens": 11,
        "outputTokens": 3,
        "cachedInputTokens": 4,
        "cacheWriteTokens": 7,
    }


async def test_with_retries_caps_retry_after(retry_delays: list[float]) -> None:
    attempts = 0

    async def call() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TransientError("HTTP 429: slow down", retry_after_s=86_400)
        return "ok"

    assert await with_retries(call, retries=1, what="test") == "ok"
    assert retry_delays == [600.0]


@pytest.mark.parametrize("base", [math.nan, math.inf, -1.0])
async def test_with_retries_bounds_a_broken_backoff(
    base: float, retry_delays: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #111: whatever the backoff computes, the retry loop sleeps a delay within
    [0, MAX_RETRY_DELAY_S], never NaN; and a non-finite or negative Retry-After is clamped."""
    monkeypatch.setattr(base_module, "RETRY_BASE_S", base)
    attempts = 0

    async def call() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TransientError("HTTP 503: down")
        if attempts == 2:
            raise TransientError("HTTP 429", retry_after_s=base)
        return "ok"

    assert await with_retries(call, retries=2, what="test") == "ok"
    assert len(retry_delays) == 2
    assert all(0.0 <= d <= base_module.MAX_RETRY_DELAY_S for d in retry_delays), retry_delays


async def test_with_retries_without_retries_fails_at_once(retry_delays: list[float]) -> None:
    async def call() -> str:
        raise TransientError("HTTP 503: down")

    with pytest.raises(
        TranslationError, match=r"test failed after 1 attempt\(s\): HTTP 503"
    ) as err:
        await with_retries(call, retries=0, what="test")
    assert err.value.retryable and retry_delays == []


def test_errors_redact_registered_secrets() -> None:
    from parlarr.core.redact import register_secret

    register_secret("sk-unit-secret-value")
    assert "sk-unit-secret-value" not in str(TranslationError("bad key sk-unit-secret-value"))
    assert "sk-unit-secret-value" not in str(TransientError("bad key sk-unit-secret-value"))

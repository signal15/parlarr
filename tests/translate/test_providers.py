"""Anthropic and OpenAI-compatible providers: request shapes, structured-output modes, retries
with backoff and Retry-After, error mapping and secret hygiene (acceptance 7)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from parlarr.core import http
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.translate.base import (
    LlmProvider,
    LlmRequest,
    ModelUnavailable,
    TransientError,
    TranslationError,
)
from parlarr.translate.providers import anthropic as anthropic_provider
from parlarr.translate.providers import build_provider
from parlarr.translate.schema import SCHEMA_NAME, TRANSLATION_SCHEMA
from tests.corpus import lines
from tests.mocks import llm_openai
from tests.mocks.llm_responder import LlmMockServer
from tests.mocks.server import serve

pytestmark = pytest.mark.anyio

LINE = lines("fr")[0]
SYSTEM = "Invented system prompt for provider tests."
USER = f'Translate these 1 cues:\n[\n{{"i": 1, "text": "{LINE["text"]}"}}\n]'
PATHS = {"anthropic": "/v1/messages", "openai_compatible": "/v1/chat/completions"}
MODELS = {"anthropic": "claude-test-model", "openai_compatible": "test-chat-model"}


def llm_request(provider: str = "anthropic", **extra: Any) -> LlmRequest:
    fields: dict[str, Any] = {
        "model": MODELS[provider],
        "system": SYSTEM,
        "user": USER,
        "schema_name": SCHEMA_NAME,
        "json_schema": TRANSLATION_SCHEMA,
        "temperature": 0.2,
        "max_output_tokens": 4000,
        "timeout_s": 10,
    }
    return LlmRequest(**(fields | extra))


async def complete(provider: LlmProvider, request: LlmRequest) -> Any:
    try:
        return await provider.complete_json(request)
    finally:
        await provider.aclose()


def expected_answer() -> dict[str, Any]:
    lit = [{"gloss": gloss, "token": token} for gloss, token in LINE["lit"]]
    item = {"i": 1, "tokens": LINE["tokens"], "translit": None, "vocalized": None}
    return {"cues": [item | {"lit": lit, "natural": LINE["natural"], "notes": []}]}


@pytest.fixture
def mocks(anthropic_mock: LlmMockServer, openai_mock: LlmMockServer) -> dict[str, LlmMockServer]:
    return {"anthropic": anthropic_mock, "openai_compatible": openai_mock}


@pytest.mark.integration
async def test_anthropic_request_uses_json_outputs_and_cached_system_prompt(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    response = await complete(build_provider("anthropic", translation_settings), llm_request())
    call = anthropic_mock.calls[0]
    body = call.json()
    assert body["model"] == "claude-test-model"
    assert body["max_tokens"] == 4000
    assert body["system"] == [
        {"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}
    ]
    assert body["messages"] == [{"role": "user", "content": USER}]
    assert body["output_config"] == {
        "format": {"type": "json_schema", "schema": TRANSLATION_SCHEMA},
        "effort": "low",  # keeps adaptive thinking (billed as output) short
    }
    assert "temperature" not in body and "tool_choice" not in body and "tools" not in body
    assert call.headers["anthropic-version"] == "2026-10-21"
    assert call.headers["authorization"] == "Bearer sk-ant-test"
    assert response.data == expected_answer()
    assert response.stop_reason == "end_turn"
    assert response.usage.cache_write_tokens == len(SYSTEM) // 4


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["json_schema", "tools", "prompt"])
async def test_openai_compatible_structured_output_modes(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer, mode: str
) -> None:
    translation_settings.openai_compatible.structured_output = mode
    provider = build_provider("openai_compatible", translation_settings)
    response = await complete(provider, llm_request("openai_compatible"))
    call = openai_mock.calls[0]
    body = call.json()
    assert call.headers["authorization"] == "Bearer sk-test-openai"
    assert body["temperature"] == 0.2 and body["max_tokens"] == 4000
    system = body["messages"][0]["content"]
    if mode == "json_schema":
        assert body["response_format"] == {
            "type": "json_schema",
            "json_schema": {"name": SCHEMA_NAME, "schema": TRANSLATION_SCHEMA, "strict": True},
        }
    elif mode == "tools":
        assert body["tools"][0]["function"]["parameters"] == TRANSLATION_SCHEMA
        assert body["tool_choice"] == {"type": "function", "function": {"name": SCHEMA_NAME}}
    else:
        assert "response_format" not in body and "tools" not in body
        assert system.startswith(SYSTEM) and '"additionalProperties": false' in system
    assert response.data == expected_answer()
    assert response.usage.input_tokens == len(call.body) // 4


@pytest.mark.integration
async def test_openai_auto_mode_falls_back_and_remembers_the_working_mode(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    prompt_only = llm_openai.create_app(supported_modes=("prompt",))
    with serve(prompt_only) as url:
        translation_settings.openai_compatible.base_url = f"{url}/v1"
        provider = build_provider("openai_compatible", translation_settings)
        try:
            first = await provider.complete_json(llm_request("openai_compatible"))
            second = await provider.complete_json(llm_request("openai_compatible"))
        finally:
            await provider.aclose()
    bodies = [call.json() for call in prompt_only.calls]
    assert ["response_format" in b for b in bodies] == [True, False, False, False]
    assert ["tools" in b for b in bodies] == [False, True, False, False]
    assert first.data == second.data == expected_answer()


@pytest.mark.integration
async def test_anthropic_model_rejecting_effort_is_asked_again_without_it(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    error = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": "output_config.effort: this model does not support effort",
        },
    }
    anthropic_mock.fail("POST /v1/messages", status=400, body=error)
    provider = build_provider("anthropic", translation_settings)
    try:
        first = await provider.complete_json(llm_request())
        second = await provider.complete_json(llm_request())
    finally:
        await provider.aclose()
    efforts = [call.json()["output_config"].get("effort") for call in anthropic_mock.calls]
    assert efforts == ["low", None, None]  # the model is remembered
    assert first.data == second.data == expected_answer()


@pytest.mark.integration
async def test_anthropic_effort_fallback_holds_for_parallel_batches(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    error = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": "output_config.effort: this model does not support effort",
        },
    }
    anthropic_mock.fail("POST /v1/messages", status=400, body=error, times=2)
    anthropic_mock.latency_s = 0.2  # both first requests are in flight before either 400
    provider = build_provider("anthropic", translation_settings)
    try:
        answers = await asyncio.gather(
            provider.complete_json(llm_request()), provider.complete_json(llm_request())
        )
    finally:
        await provider.aclose()
    efforts = [call.json()["output_config"].get("effort") for call in anthropic_mock.calls]
    assert efforts == ["low", "low", None, None]
    assert [a.data for a in answers] == [expected_answer()] * 2


@pytest.mark.integration
@pytest.mark.parametrize(
    ("message", "sent", "absent"),
    [
        (
            "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens'.",
            "max_completion_tokens",
            "max_tokens",
        ),
        ("Unsupported value: 'temperature' does not support 0.2.", "max_tokens", "temperature"),
    ],
)
async def test_openai_adapts_to_parameters_a_400_names(
    translation_settings: TranslationSettings,
    openai_mock: LlmMockServer,
    message: str,
    sent: str,
    absent: str,
) -> None:
    error = {"error": {"message": message, "type": "invalid_request_error"}}
    openai_mock.fail("POST /v1/chat/completions", status=400, body=error)
    provider = build_provider("openai_compatible", translation_settings)
    response = await complete(provider, llm_request("openai_compatible"))
    retried = openai_mock.calls[1].json()
    assert sent in retried and absent not in retried
    assert "response_format" in retried  # same mode, not a mode fallback
    assert response.data == expected_answer()


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_rate_limit_retried_after_retry_after_seconds(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    retry_delays: list[float],
    provider: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    mock = mocks[provider]
    mock.fail(f"POST {PATHS[provider]}", status=429, headers={"retry-after": "2"})
    response = await complete(build_provider(provider, translation_settings), llm_request(provider))
    assert response.data == expected_answer()
    assert len(mock.calls) == 2
    assert retry_delays == [2.0]  # the retry waited at least the 2 s the server asked for
    assert "retrying in 2.0 s" in caplog.text
    assert "sk-ant-test" not in caplog.text and "sk-test-openai" not in caplog.text


@pytest.mark.integration
@pytest.mark.parametrize(("provider", "status"), [("anthropic", 529), ("openai_compatible", 502)])
async def test_server_errors_retried_with_exponential_backoff_then_fail(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    retry_delays: list[float],
    provider: str,
    status: int,
) -> None:
    mock = mocks[provider]
    mock.fail(f"POST {PATHS[provider]}", status=status, times=None)
    with pytest.raises(TranslationError, match=f"HTTP {status}") as caught:
        await complete(build_provider(provider, translation_settings), llm_request(provider))
    assert caught.value.retryable is True
    assert caught.value.code == "translation_failed"
    assert len(mock.calls) == translation_settings.retries + 1
    base = 0.01  # RETRY_BASE_S in the retry_delays fixture
    assert base <= retry_delays[0] <= 2 * base
    assert 2 * base <= retry_delays[1] <= 3 * base


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_api_key_never_appears_in_errors_or_logs(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    provider: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "sk-wrong-secret-0123456789"
    settings = translation_settings.model_copy(deep=True)
    getattr(settings, provider).api_key = SecretStr(secret)
    with pytest.raises(TranslationError, match="HTTP 401") as caught:
        await complete(build_provider(provider, settings), llm_request(provider))
    assert caught.value.retryable is False
    assert len(mocks[provider].calls) == 1  # authentication errors are not retried
    assert secret not in str(caught.value) and secret not in caplog.text
    check = build_provider(provider, settings)
    try:
        result = await check.check(MODELS[provider])
    finally:
        await check.aclose()
    assert not result.ok and "401" in result.message and secret not in result.message


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_check_reports_model_availability(
    translation_settings: TranslationSettings, provider: str
) -> None:
    checker = build_provider(provider, translation_settings)
    try:
        ok = await checker.check(MODELS[provider])
        missing = await checker.check("not-a-model")
    finally:
        await checker.aclose()
    assert ok.ok and MODELS[provider] in ok.message
    assert not missing.ok and missing.details == {"models": 2 if provider == "anthropic" else 1}


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["malformed", "empty"])
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_unreadable_response_body_is_retried(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    retry_delays: list[float],
    provider: str,
    kind: str,
) -> None:
    mocks[provider].fail(f"POST {PATHS[provider]}", kind=kind)
    response = await complete(build_provider(provider, translation_settings), llm_request(provider))
    assert response.data == expected_answer()
    assert len(mocks[provider].calls) == 2 and len(retry_delays) == 1


@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
def test_provider_without_key_or_url_is_not_configured(provider: str) -> None:
    with pytest.raises(TranslationError) as caught:
        build_provider(provider, TranslationSettings())
    assert caught.value.code == "provider_not_configured"


@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_blocked_destination_is_not_retried(provider: str, retry_delays: list[float]) -> None:
    settings = TranslationSettings.model_validate(
        {
            "anthropic": {"api_key": "sk-ant-test", "base_url": "http://169.254.169.254"},
            "openai_compatible": {"base_url": "http://169.254.169.254/v1"},
        }
    )
    with pytest.raises(TranslationError, match="destination not allowed") as caught:
        await complete(build_provider(provider, settings), llm_request(provider))
    assert caught.value.retryable is False
    assert retry_delays == []


UNREACHABLE = TranslationSettings.model_validate(
    {
        "anthropic": {"api_key": "sk-ant-test", "base_url": "https://anthropic.invalid"},
        "openai_compatible": {"base_url": "https://openai.invalid/v1"},
        "retries": 1,
    }
)


@pytest.fixture
def failing_transport(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> list[httpx2.Request]:
    """Outbound clients whose every request raises ``request.param`` (fake transport)."""
    seen: list[httpx2.Request] = []
    error: type[httpx2.TransportError] = request.param

    def handler(outgoing: httpx2.Request) -> httpx2.Response:
        seen.append(outgoing)
        raise error("simulated failure", request=outgoing)

    def fake_client(
        policy: http.OutboundPolicy,
        *,
        timeout: float,
        headers: dict[str, str] | None = None,
        base_url: str | None = None,
        max_response_bytes: int | None = None,
    ) -> httpx2.AsyncClient:
        transport = httpx2.MockTransport(handler)
        return httpx2.AsyncClient(
            transport=transport, timeout=timeout, headers=headers, base_url=base_url or ""
        )

    monkeypatch.setattr(http, "create_client", fake_client)
    return seen


@pytest.mark.parametrize(
    ("failing_transport", "message"),
    [(httpx2.ReadTimeout, "request timed out"), (httpx2.ConnectError, "connection failed")],
    indirect=["failing_transport"],
)
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_timeouts_and_connection_errors_are_retried(
    provider: str, failing_transport: list[httpx2.Request], retry_delays: list[float], message: str
) -> None:
    with pytest.raises(TranslationError, match=message) as caught:
        await complete(build_provider(provider, UNREACHABLE), llm_request(provider))
    assert caught.value.retryable is True
    assert len(failing_transport) == 2 and len(retry_delays) == 1


@pytest.mark.parametrize("failing_transport", [httpx2.ConnectError], indirect=True)
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_check_reports_connection_failure(
    provider: str, failing_transport: list[httpx2.Request]
) -> None:
    checker = build_provider(provider, UNREACHABLE)
    try:
        result = await checker.check(MODELS[provider])
    finally:
        await checker.aclose()
    assert not result.ok and "connection failed" in result.message


@pytest.mark.integration
async def test_openai_check_reports_http_errors(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    openai_mock.fail("GET /v1/models", status=404, body={"detail": "no model list here"})
    checker = build_provider("openai_compatible", translation_settings)
    try:
        result = await checker.check(MODELS["openai_compatible"])
    finally:
        await checker.aclose()
    assert not result.ok and result.message.startswith("HTTP 404")


@pytest.mark.integration
async def test_openai_answer_without_choices_is_no_answer(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    openai_mock.fail("POST /v1/chat/completions", status=200, body={"unexpected": True})
    provider = build_provider("openai_compatible", translation_settings)
    response = await complete(provider, llm_request("openai_compatible"))
    assert response.data is None and response.usage.input_tokens == 0


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_upstream_error_echoing_the_key_is_redacted_and_clipped(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    provider: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    key = getattr(translation_settings, provider).api_key.get_secret_value()
    echo = f"bad request for key {key} " + "x" * 500
    body = (
        {"type": "error", "error": {"type": "invalid_request_error", "message": echo}}
        if provider == "anthropic"
        else {"error": {"message": echo, "type": "invalid_request_error"}}
    )
    mocks[provider].fail(f"POST {PATHS[provider]}", status=422, body=body)
    with pytest.raises(TranslationError, match="HTTP 422") as caught:
        await complete(build_provider(provider, translation_settings), llm_request(provider))
    message = str(caught.value)
    assert key not in message and "***" in message
    assert len(message) < 260
    assert key not in caplog.text


HUGE = {"padding": "x" * (4 * 1024 * 1024 + 1)}  # over the 4 MiB cap for max_output_tokens 16000


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_oversized_response_is_rejected_without_retry(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    retry_delays: list[float],
    provider: str,
) -> None:
    mocks[provider].fail(f"POST {PATHS[provider]}", status=200, body=HUGE)
    with pytest.raises(TranslationError, match="larger than 4194304 bytes") as caught:
        await complete(build_provider(provider, translation_settings), llm_request(provider))
    assert caught.value.retryable is False
    assert len(mocks[provider].calls) == 1 and retry_delays == []
    assert mocks[provider].calls[0].headers["accept-encoding"] == "identity"


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_check_rejects_an_oversized_model_list(
    translation_settings: TranslationSettings, mocks: dict[str, LlmMockServer], provider: str
) -> None:
    mocks[provider].fail("GET /v1/models", status=200, body=HUGE)
    checker = build_provider(provider, translation_settings)
    try:
        result = await checker.check(MODELS[provider])
    finally:
        await checker.aclose()
    assert not result.ok and "larger than 4194304 bytes" in result.message


def chat_answer(content: str, usage: dict[str, Any]) -> dict[str, Any]:
    message = {"role": "assistant", "content": content}
    choice = {"index": 0, "message": message, "finish_reason": "stop"}
    return {"model": MODELS["openai_compatible"], "choices": [choice], "usage": usage}


@pytest.mark.integration
async def test_openai_reported_usage_is_clamped(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    usage = {
        "prompt_tokens": 1000,
        "completion_tokens": -500000,
        "prompt_tokens_details": {"cached_tokens": 900000},
    }
    answer = json.dumps(expected_answer())
    openai_mock.fail("POST /v1/chat/completions", status=200, body=chat_answer(answer, usage))
    provider = build_provider("openai_compatible", translation_settings)
    response = await complete(provider, llm_request("openai_compatible"))
    assert response.data == expected_answer()
    assert response.usage.input_tokens == 1000
    assert response.usage.output_tokens == 0
    assert response.usage.cached_input_tokens == 1000  # never more than the prompt


@pytest.mark.integration
async def test_answer_with_an_over_long_integer_goes_to_repair(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    answer = '{"cues": [{"i": ' + "9" * 5000 + "}]}"
    openai_mock.fail("POST /v1/chat/completions", status=200, body=chat_answer(answer, {}))
    provider = build_provider("openai_compatible", translation_settings)
    response = await complete(provider, llm_request("openai_compatible"))
    assert response.data == {"cues": []}  # nothing usable; the batch asks again


# --- model list and retired models (issue #11) ---


def anthropic_models(*models: dict[str, Any]) -> dict[str, Any]:
    data = [
        {"type": "model", "display_name": m["id"], "created_at": "2026-01-01T00:00:00Z"} | m
        for m in models
    ]
    return {"data": data, "has_more": False, "first_id": None, "last_id": None}


def model_list(provider: str, *ids: str) -> dict[str, Any]:
    if provider == "anthropic":
        return anthropic_models(*({"id": i, "lifecycle": "active"} for i in ids))
    return {"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}


@pytest.mark.integration
async def test_anthropic_list_models_keeps_lifecycle_and_asks_for_retired_models(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    body = anthropic_models(
        {"id": "claude-new-2", "lifecycle": "active", "line": "sonnet",
         "created_at": "2026-06-01T00:00:00Z"},
        {"id": "claude-old-1", "lifecycle": "deprecated", "line": "sonnet",
         "retires_at": "2027-01-15T00:00:00Z"},
        {"id": "claude-gone-0", "lifecycle": "retired", "line": "sonnet"},
    )  # fmt: skip
    anthropic_mock.fail("GET /v1/models", status=200, body=body, times=2)
    provider = build_provider("anthropic", translation_settings)
    try:
        models = await provider.list_models()
        retired = await provider.check("claude-gone-0")
    finally:
        await provider.aclose()
    assert [(m.id, m.lifecycle, m.line) for m in models] == [
        ("claude-new-2", "active", "sonnet"),
        ("claude-old-1", "deprecated", "sonnet"),
        ("claude-gone-0", "retired", "sonnet"),
    ]
    assert models[1].retires_at is not None and models[1].retires_at.year == 2027
    query = anthropic_mock.calls[0].query
    assert sorted(v for k, vs in query.items() if k.startswith("lifecycle") for v in vs) == [
        "active", "deprecated", "retired",
    ]  # fmt: skip
    assert not retired.ok and retired.message == "model claude-gone-0 is not offered"


@pytest.mark.integration
async def test_anthropic_list_models_stops_on_a_server_that_pages_without_end(
    translation_settings: TranslationSettings, anthropic_mock: LlmMockServer
) -> None:
    body = anthropic_models({"id": "m1", "lifecycle": "active"}) | {
        "has_more": True,
        "last_id": "m1",
    }
    anthropic_mock.fail("GET /v1/models", status=200, body=body, times=None)
    provider = build_provider("anthropic", translation_settings)
    try:
        models = await provider.list_models()
    finally:
        await provider.aclose()
    assert [m.id for m in models] == ["m1"]
    assert len(anthropic_mock.calls_to("GET", "/v1/models")) == 2  # the repeated page ends it


@pytest.mark.integration
async def test_anthropic_list_models_has_one_deadline_for_every_page(
    translation_settings: TranslationSettings,
    anthropic_mock: LlmMockServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only the total deadline is short: the 2 s answer is well inside the per-request timeout.
    monkeypatch.setattr(anthropic_provider, "MODEL_LIST_DEADLINE_S", 0.3)
    anthropic_mock.fail("GET /v1/models", kind="timeout", delay_s=2.0, times=None)
    provider = build_provider("anthropic", translation_settings)
    try:
        with pytest.raises(TransientError):
            await provider.list_models()
    finally:
        await provider.aclose()


@pytest.mark.integration
async def test_openai_list_models_returns_the_ids(
    translation_settings: TranslationSettings, openai_mock: LlmMockServer
) -> None:
    openai_mock.fail("GET /v1/models", status=200, body=model_list("openai_compatible", "a", "b"))
    provider = build_provider("openai_compatible", translation_settings)
    try:
        models = await provider.list_models()
    finally:
        await provider.aclose()
    assert [m.id for m in models] == ["a", "b"] and models[0].lifecycle is None


@pytest.mark.integration
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_model_not_found_raises_model_unavailable(
    translation_settings: TranslationSettings, mocks: dict[str, LlmMockServer], provider: str
) -> None:
    mocks[provider].fail(f"POST {PATHS[provider]}", status=404)
    mocks[provider].fail("GET /v1/models", status=200, body=model_list(provider, "other-model"))
    with pytest.raises(ModelUnavailable) as caught:
        await complete(build_provider(provider, translation_settings), llm_request(provider))
    assert caught.value.code == "model_unavailable" and caught.value.retryable is False
    assert caught.value.model == MODELS[provider]
    assert str(caught.value) == (
        f"model {MODELS[provider]} is no longer offered; choose another in Settings → Translation"
    )


@pytest.mark.integration
@pytest.mark.parametrize("list_status", [200, 500])
@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible"])
async def test_a_4xx_for_a_listed_model_or_without_a_list_fails_as_before(
    translation_settings: TranslationSettings,
    mocks: dict[str, LlmMockServer],
    provider: str,
    list_status: int,
) -> None:
    mocks[provider].fail(f"POST {PATHS[provider]}", status=404)
    mocks[provider].fail(
        "GET /v1/models",
        status=list_status,
        body=model_list(provider, MODELS[provider]) if list_status == 200 else None,
        times=None,
    )
    with pytest.raises(TranslationError, match="HTTP 404") as caught:
        await complete(build_provider(provider, translation_settings), llm_request(provider))
    assert not isinstance(caught.value, ModelUnavailable)
    assert caught.value.code == "translation_failed"

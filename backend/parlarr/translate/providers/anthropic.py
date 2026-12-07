"""Anthropic Messages API provider (official SDK on an httpx2 client from ``parlarr.core.http``).

Structured output uses the API's native JSON outputs (``output_config.format`` with the batch
schema): forced tool use (``tool_choice`` of type ``tool``) is rejected by the current models
(Claude Sonnet 5.5, Opus 5.5). The SDK (2.x) sends API version 2026-10-21, which rejects
``temperature`` on every model, so ``LlmRequest.temperature`` is not sent. The system prompt
carries ``cache_control`` so every batch of a job after the first reads it from the cache.

Current models think adaptively by default (Claude Sonnet 5.5 at effort ``high``); thinking
tokens are billed as output and count against ``max_tokens``. Requests therefore send
``output_config.effort`` ``low``: translating a batch against a fixed schema needs little
reasoning, and low effort keeps thinking short. A model that rejects the effort parameter
(older models such as Claude Haiku 4.5) answers 400 naming it; the request is then repeated
without it, and that model is remembered for the life of the process.

The model list asks for every lifecycle stage, so a retired model is still listed with its line
(the daily model check names the newest model of that line, issue #11). Any other 4xx answer to
a request makes the provider fetch the list: a model it no longer offers raises
``ModelUnavailable``, which pauses the job instead of failing it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Literal

import anthropic
from anthropic.types import OutputConfigParam

from parlarr.core import http
from parlarr.core.health import CheckResult
from parlarr.core.http import BlockedDestinationError, OutboundPolicy, ResponseTooLargeError
from parlarr.core.redact import register_secret
from parlarr.settings.sections.translation import AnthropicProviderConfig
from parlarr.translate.base import (
    MODEL_LIST_TIMEOUT_S,
    LlmRequest,
    LlmResponse,
    ModelInfo,
    ModelUnavailable,
    TokenUsage,
    TransientError,
    TranslationError,
    check_model,
    model_gone,
    parse_json_object,
    token_count,
    upstream_text,
    with_retries,
)

EFFORT: Literal["low"] = "low"
LIFECYCLES: list[Literal["active", "deprecated", "retired"]] = ["active", "deprecated", "retired"]
MAX_LISTED_MODELS = 5000  # stop paging past this many models
MODEL_LIST_DEADLINE_S = MODEL_LIST_TIMEOUT_S  # every page of one model list together
_no_effort: set[tuple[str, str]] = set()  # (base URL, model) pairs that reject output_config.effort


class AnthropicProvider:
    name: Literal["anthropic", "openai_compatible"] = "anthropic"

    def __init__(
        self,
        config: AnthropicProviderConfig,
        *,
        timeout_s: float,
        retries: int,
        max_response_bytes: int,
    ) -> None:
        if config.api_key is None or not config.api_key.get_secret_value():
            raise TranslationError(
                "the Anthropic provider has no API key", code="provider_not_configured"
            )
        key = config.api_key.get_secret_value()
        register_secret(key)
        self._retries = retries
        self._base_url = config.base_url
        self._http = http.create_client(
            OutboundPolicy(allow_link_local=config.allow_link_local),
            timeout=timeout_s,
            max_response_bytes=max_response_bytes,
        )
        self._client = anthropic.AsyncAnthropic(
            api_key=key,
            base_url=config.base_url,
            http_client=self._http,
            max_retries=0,  # Parlarr retries itself (with_retries)
            timeout=timeout_s,
        )

    async def complete_json(self, request: LlmRequest) -> LlmResponse:
        try:
            message = await self._create(request)
        except TranslationError as exc:
            if await model_gone(self, request.model, exc):
                raise ModelUnavailable(request.model) from exc
            raise
        text = "".join(block.text for block in message.content if block.type == "text")
        usage = message.usage
        cached = token_count(usage.cache_read_input_tokens)
        return LlmResponse(
            data=parse_json_object(text),
            text=text,
            usage=TokenUsage(
                input_tokens=token_count(usage.input_tokens) + cached,
                output_tokens=token_count(usage.output_tokens),
                cached_input_tokens=cached,
                cache_write_tokens=token_count(usage.cache_creation_input_tokens),
            ),
            model=message.model,
            stop_reason=message.stop_reason,
        )

    async def _create(self, request: LlmRequest) -> anthropic.types.Message:
        key = (self._base_url, request.model)
        # Decide the fallback from what the failed attempt sent, not from the shared set: with
        # batches in parallel another task may add the key while this one waits for its 400.
        sent_effort = False

        async def call() -> anthropic.types.Message:
            nonlocal sent_effort
            output_config: OutputConfigParam = {
                "format": {"type": "json_schema", "schema": request.json_schema}
            }
            sent_effort = key not in _no_effort
            if sent_effort:
                output_config["effort"] = EFFORT
            return await self._client.messages.create(
                model=request.model,
                max_tokens=request.max_output_tokens,
                system=[
                    {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
                ],
                messages=[{"role": "user", "content": request.user}],
                output_config=output_config,
                timeout=request.timeout_s,
            )

        try:
            return await with_retries(
                lambda: _guard(call()), retries=self._retries, what="Anthropic"
            )
        except TranslationError as exc:
            if not sent_effort or not _rejects_effort(exc):
                raise
            _no_effort.add(key)
            return await with_retries(
                lambda: _guard(call()), retries=self._retries, what="Anthropic"
            )

    async def list_models(self) -> list[ModelInfo]:
        # One deadline for every page: a server that keeps answering has_more must not hold the
        # caller (the models endpoint, the daily check, a job that asks whether its model is gone).
        try:
            async with asyncio.timeout(MODEL_LIST_DEADLINE_S):
                return await _guard(self._list_models())
        except TimeoutError as exc:
            raise TransientError("the model list timed out") from exc

    async def _list_models(self) -> list[ModelInfo]:
        models: dict[str, ModelInfo] = {}
        async for m in self._client.models.list(
            lifecycle=LIFECYCLES, limit=1000, timeout=MODEL_LIST_TIMEOUT_S
        ):
            if m.id in models or len(models) >= MAX_LISTED_MODELS:
                break  # a page seen before, or more models than any provider offers
            # from_attributes: a proxy behind a custom base URL may leave out the lifecycle fields.
            models[m.id] = ModelInfo.model_validate(m, from_attributes=True)
        return list(models.values())

    async def check(self, model: str) -> CheckResult:
        return await check_model(self, model)

    async def aclose(self) -> None:
        await self._client.close()
        await self._http.aclose()


def _rejects_effort(exc: TranslationError) -> bool:
    message = str(exc)
    return message.startswith("HTTP 400") and "effort" in message


async def _guard[T](awaitable: Awaitable[T]) -> T:
    """Map SDK errors to TransientError (retry) or TranslationError (give up)."""
    try:
        return await awaitable
    except anthropic.APITimeoutError as exc:
        raise TransientError("request timed out") from exc
    except ValueError as exc:  # a 200 whose body is not JSON (the SDK lets the decoder error out)
        raise TransientError("unreadable response body") from exc
    except anthropic.APIConnectionError as exc:
        if isinstance(exc.__cause__, BlockedDestinationError):
            raise TranslationError(f"destination not allowed: {exc.__cause__}") from exc
        if isinstance(exc.__cause__, ResponseTooLargeError):
            raise TranslationError(f"unusable response: {exc.__cause__}") from exc
        raise TransientError(f"connection failed: {exc.__cause__ or exc}") from exc
    except anthropic.APIStatusError as exc:
        status = exc.status_code
        detail = f"HTTP {status}: {upstream_text(exc.message)}"
        if status in (408, 409, 429) or status >= 500:
            retry_after = http.parse_retry_after(exc.response.headers.get("retry-after"))
            raise TransientError(detail, retry_after_s=retry_after) from exc
        raise TranslationError(detail) from exc

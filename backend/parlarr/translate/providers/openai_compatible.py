"""OpenAI-compatible chat completions provider (OpenAI, OpenRouter, Ollama, LM Studio, vLLM,
LiteLLM) over plain httpx2 calls to ``{base_url}/chat/completions``.

Structured output mode ``auto`` tries a strict JSON schema response format, then one forced
function call, then prompt-only (schema appended to the system prompt, first JSON object taken
from the answer). The first mode that does not answer 400 is remembered per (base URL, model)
for the life of the process. A 400 that names ``max_tokens`` or ``temperature`` (OpenAI's
reasoning models) switches to ``max_completion_tokens`` or drops the temperature instead. Any
other 4xx answer makes the provider fetch ``{base_url}/models``: a model the server no longer
lists raises ``ModelUnavailable``, which pauses the job instead of failing it (issue #11).
"""

from __future__ import annotations

import json
import logging
from functools import partial
from typing import Any, Literal

import httpx2

from parlarr.core import http
from parlarr.core.health import CheckResult
from parlarr.core.http import BlockedDestinationError, OutboundPolicy, ResponseTooLargeError
from parlarr.core.redact import register_secret
from parlarr.settings.sections.translation import OpenAICompatibleProviderConfig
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

logger = logging.getLogger(__name__)

MODES = ("json_schema", "tools", "prompt")
_working_mode: dict[tuple[str, str], str] = {}
_quirks: dict[tuple[str, str], set[str]] = {}


class OpenAICompatibleProvider:
    name: Literal["anthropic", "openai_compatible"] = "openai_compatible"

    def __init__(
        self,
        config: OpenAICompatibleProviderConfig,
        *,
        timeout_s: float,
        retries: int,
        max_response_bytes: int,
    ) -> None:
        if not config.base_url:
            raise TranslationError(
                "the OpenAI-compatible provider has no base URL", code="provider_not_configured"
            )
        key = config.api_key.get_secret_value() if config.api_key else ""
        register_secret(key)
        self._base_url = config.base_url.rstrip("/")
        self._mode = config.structured_output
        self._retries = retries
        self._client = http.create_client(
            OutboundPolicy(allow_link_local=config.allow_link_local),
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {key}"} if key else None,
            base_url=self._base_url + "/",
            max_response_bytes=max_response_bytes,
        )

    async def complete_json(self, request: LlmRequest) -> LlmResponse:
        key = (self._base_url, request.model)
        if self._mode != "auto":
            modes: list[str] = [self._mode]
        else:
            modes = [_working_mode[key]] if key in _working_mode else list(MODES)
        for mode in modes:
            response = await self._send(request, mode, key)
            if response.status_code == 400 and mode != modes[-1]:
                logger.info("OpenAI-compatible: %s mode rejected; trying the next mode", mode)
                continue
            if response.status_code >= 400:
                error = TranslationError(f"HTTP {response.status_code}: {_error_message(response)}")
                if await model_gone(self, request.model, error):
                    raise ModelUnavailable(request.model) from error
                raise error
            if self._mode == "auto":
                _working_mode[key] = mode
            return _parse(response, mode, request.model)
        raise AssertionError("unreachable: the last mode always returns or raises")

    async def _send(self, request: LlmRequest, mode: str, key: tuple[str, str]) -> httpx2.Response:
        quirks = _quirks.setdefault(key, set())
        while True:
            body = _body(request, mode, quirks)
            response = await with_retries(
                partial(self._post, body, request.timeout_s),
                retries=self._retries,
                what="OpenAI-compatible",
            )
            quirk = _quirk(response, quirks)
            if quirk is None:
                return response
            quirks.add(quirk)

    async def _post(self, body: dict[str, Any], timeout_s: float) -> httpx2.Response:
        try:
            response = await self._client.post("chat/completions", json=body, timeout=timeout_s)
        except BlockedDestinationError as exc:
            raise TranslationError(f"destination not allowed: {exc}") from exc
        except ResponseTooLargeError as exc:
            raise TranslationError(f"unusable response: {exc}") from exc
        except httpx2.TimeoutException as exc:
            raise TransientError("request timed out") from exc
        except httpx2.TransportError as exc:
            raise TransientError(f"connection failed: {exc}") from exc
        status = response.status_code
        if status in (408, 409, 429) or status >= 500:
            raise TransientError(
                f"HTTP {status}: {_error_message(response)}",
                retry_after_s=http.parse_retry_after(response.headers.get("retry-after")),
            )
        if status < 400:
            try:
                response.json()
            except ValueError as exc:
                raise TransientError("unreadable response body") from exc
        return response

    async def list_models(self) -> list[ModelInfo]:
        """``GET {base_url}/models``; ``data[].id`` is the only field every server sends."""
        try:
            response = await self._client.get("models", timeout=MODEL_LIST_TIMEOUT_S)
        except BlockedDestinationError as exc:
            raise TranslationError(f"destination not allowed: {exc}") from exc
        except ResponseTooLargeError as exc:
            raise TranslationError(f"unusable response: {exc}") from exc
        except httpx2.HTTPError as exc:
            raise TransientError(f"connection failed: {upstream_text(str(exc))}") from exc
        if response.status_code != 200:
            raise TranslationError(f"HTTP {response.status_code}: {_error_message(response)}")
        try:
            return [ModelInfo(id=m["id"]) for m in response.json()["data"]]
        except ValueError, KeyError, TypeError:
            raise TranslationError("the server's model list is not understood") from None

    async def check(self, model: str) -> CheckResult:
        return await check_model(self, model)

    async def aclose(self) -> None:
        await self._client.aclose()


def _body(request: LlmRequest, mode: str, quirks: set[str]) -> dict[str, Any]:
    system = request.system
    if mode == "prompt":
        system += "\n\nReply with only a JSON object that matches this JSON schema:\n" + json.dumps(
            request.json_schema
        )
    body: dict[str, Any] = {
        "model": request.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": request.user},
        ],
    }
    limit = "max_completion_tokens" if "max_completion_tokens" in quirks else "max_tokens"
    body[limit] = request.max_output_tokens
    if "no_temperature" not in quirks:
        body["temperature"] = request.temperature
    if mode == "json_schema":
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": request.schema_name,
                "schema": request.json_schema,
                "strict": True,
            },
        }
    elif mode == "tools":
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": request.schema_name,
                    "description": "Return the translated cues.",
                    "parameters": request.json_schema,
                },
            }
        ]
        body["tool_choice"] = {"type": "function", "function": {"name": request.schema_name}}
    return body


def _quirk(response: httpx2.Response, quirks: set[str]) -> str | None:
    """The request change a 400 asks for, if it names a parameter this provider can adapt."""
    if response.status_code != 400:
        return None
    text = response.text
    if "max_tokens" in text and "max_completion_tokens" not in quirks:
        return "max_completion_tokens"
    if "temperature" in text and "no_temperature" not in quirks:
        return "no_temperature"
    return None


def _parse(response: httpx2.Response, mode: str, model: str) -> LlmResponse:
    try:
        payload = response.json()
        message = payload["choices"][0]["message"]
        finish = payload["choices"][0].get("finish_reason")
        calls = message.get("tool_calls") if mode == "tools" else None
        text = calls[0]["function"]["arguments"] if calls else message.get("content") or ""
        if not isinstance(text, str):  # a few servers send the arguments as an object
            text = json.dumps(text, ensure_ascii=False)
        usage = payload.get("usage") or {}
        prompt = token_count(usage.get("prompt_tokens"))
        cached = token_count((usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
        tokens = TokenUsage(
            input_tokens=prompt,
            output_tokens=token_count(usage.get("completion_tokens")),
            cached_input_tokens=min(cached, prompt),
        )
        reported = payload.get("model") or model
    except ValueError, KeyError, IndexError, TypeError, AttributeError:
        logger.warning("OpenAI-compatible: unreadable response body")
        return LlmResponse(
            data=None, text=response.text[:2000], usage=TokenUsage(), model=model, stop_reason=None
        )
    return LlmResponse(
        data=parse_json_object(text), text=text, usage=tokens, model=reported, stop_reason=finish
    )


def _error_message(response: httpx2.Response) -> str:
    try:
        message = response.json()["error"]["message"]
    except ValueError, KeyError, TypeError:
        message = response.text
    return upstream_text(str(message))

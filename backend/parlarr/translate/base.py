"""Provider interface, shared request/response models and HTTP retry handling for LLM calls
(docs/design/02-contracts.md section 4.1)."""

from __future__ import annotations

import json
import logging
import random
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Any, Literal, Protocol

import anyio
from pydantic import Field

from parlarr.core import http
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.core.redact import redact

logger = logging.getLogger(__name__)

type ProgressFn = Callable[[float, str], None]
type CheckpointFn = Callable[[], Awaitable[None]]

# Exponential backoff for HTTP retries: RETRY_BASE_S * 2**attempt plus up to RETRY_BASE_S jitter.
# Tests set RETRY_BASE_S near zero and replace ``sleep`` to observe delays.
RETRY_BASE_S = 2.0
MODEL_LIST_TIMEOUT_S = 30.0  # a model list request, not the long translation timeout
MAX_RETRY_DELAY_S = 600.0  # an absurd Retry-After never stalls a job for longer
sleep = anyio.sleep


class TranslationError(Exception):
    """A translation request failed. ``code`` and ``retryable`` are read by the job system:
    ``translation_failed``, ``provider_not_configured`` or ``validation_failed``."""

    code: str = "translation_failed"
    retryable: bool = False

    def __init__(self, message: str, *, code: str = "translation_failed", retryable: bool = False):
        super().__init__(redact(message))
        self.code = code
        self.retryable = retryable


class ModelUnavailable(TranslationError):
    """The provider no longer offers ``model``: the job pauses with ``model_unavailable`` instead
    of failing (issue #11)."""

    def __init__(self, model: str) -> None:
        super().__init__(
            f"model {model} is no longer offered; choose another in Settings → Translation",
            code="model_unavailable",
        )
        self.model = model


class TransientError(Exception):
    """A provider failure worth retrying (429, 5xx, timeout, connection error)."""

    def __init__(self, message: str, *, retry_after_s: float | None = None) -> None:
        super().__init__(redact(message))
        self.retry_after_s = retry_after_s


class TokenUsage(CamelModel):
    """Token counts of one or more requests.

    ``input_tokens`` counts every prompt token billed at the input or the cached-input rate, so
    it includes ``cached_input_tokens``; ``cache_write_tokens`` are counted separately.
    """

    input_tokens: int = Field(0, ge=0)
    output_tokens: int = Field(0, ge=0)
    cached_input_tokens: int = Field(0, ge=0)
    cache_write_tokens: int = Field(0, ge=0)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
        )


class LlmRequest(CamelModel):
    model: str
    system: str
    user: str
    schema_name: str  # "parlarr_translation_batch" / "parlarr_fusion_batch"
    json_schema: dict[str, Any]
    temperature: float
    max_output_tokens: int
    timeout_s: float


class LlmResponse(CamelModel):
    data: dict[str, Any] | None  # parsed JSON object; None if nothing parseable
    text: str  # raw text (debugging, repair)
    usage: TokenUsage
    model: str  # id reported by the provider
    stop_reason: str | None


class ModelInfo(CamelModel):
    """One entry of a provider's model list. Only Anthropic sends the name, release date,
    lifecycle, retirement date and line; an OpenAI-style list has the ID alone."""

    id: str
    display_name: str | None = None
    created_at: datetime | None = None
    lifecycle: Literal["active", "deprecated", "retired"] | None = None
    retires_at: datetime | None = None
    line: str | None = None  # haiku, sonnet, opus, ...; never inferred from the ID


class LlmProvider(Protocol):
    name: Literal["anthropic", "openai_compatible"]

    async def complete_json(self, request: LlmRequest) -> LlmResponse: ...

    async def list_models(self) -> list[ModelInfo]: ...  # TranslationError or TransientError

    async def check(self, model: str) -> CheckResult: ...

    async def aclose(self) -> None: ...


def offered(models: Sequence[ModelInfo], model: str) -> bool:
    """Listed and not retired (Anthropic lists retired models only when asked to)."""
    return any(m.id == model and m.lifecycle != "retired" for m in models)


async def check_model(provider: LlmProvider, model: str) -> CheckResult:
    """``check()`` of both providers: the model list answers and offers ``model``."""
    try:
        models = await provider.list_models()
    except (TranslationError, TransientError) as exc:
        return CheckResult(ok=False, message=str(exc))
    if not offered(models, model):
        return CheckResult(
            ok=False, message=f"model {model} is not offered", details={"models": len(models)}
        )
    return CheckResult(ok=True, message=f"connected; {model} is available")


async def model_gone(provider: LlmProvider, model: str, error: TranslationError) -> bool:
    """After a 4xx answer to a model request (other than 401, a bad key, and 413, a request too
    large): True when the model list no longer offers the model. A list that cannot be fetched
    never counts as a missing model."""
    text = str(error)
    if not text.startswith("HTTP 4") or text.startswith(("HTTP 401", "HTTP 413")):
        return False
    try:
        return not offered(await provider.list_models(), model)
    except TranslationError, TransientError:
        return False


def token_count(value: object) -> int:
    """A token count reported by a provider: a non-negative integer, else 0 (a buggy or hostile
    endpoint must not lower the recorded spend)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def upstream_text(text: str) -> str:
    """Text from a provider (error messages) made safe for logs and errors: secrets redacted,
    then cut to 200 characters."""
    return redact(text)[:200]


async def with_retries[T](call: Callable[[], Awaitable[T]], *, retries: int, what: str) -> T:
    """Run ``call``, retrying ``TransientError`` up to ``retries`` times with exponential backoff
    and jitter, or after the server's ``Retry-After``. Raises ``TranslationError`` when
    exhausted."""
    attempt = 0
    while True:
        try:
            return await call()
        except TransientError as exc:
            if attempt >= retries:
                raise TranslationError(
                    f"{what} failed after {attempt + 1} attempt(s): {exc}", retryable=True
                ) from None
            delay = exc.retry_after_s
            if delay is None:
                jitter = random.uniform(0, RETRY_BASE_S)  # noqa: S311 - jitter, not cryptography
                delay = RETRY_BASE_S * 2**attempt + jitter
            delay = http.clamp_delay(delay, MAX_RETRY_DELAY_S)
            logger.warning("%s: %s; retrying in %.1f s", what, exc, delay)
            await sleep(delay)
            attempt += 1


_CUES_ARRAY = re.compile(r'"cues"\s*:\s*\[')


def parse_json_object(text: str) -> dict[str, Any] | None:
    """The first JSON object in ``text`` (prose and code fences around it are ignored).

    An answer cut off by the output limit keeps the complete items of its ``"cues"`` array.
    """
    start = text.find("{")
    if start < 0:
        return None
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(text, start)
    except ValueError:  # JSONDecodeError, or an integer longer than the 4300-digit limit
        return _salvage_cues(text, start, decoder)
    return value if isinstance(value, dict) else None


def _salvage_cues(text: str, start: int, decoder: json.JSONDecoder) -> dict[str, Any] | None:
    match = _CUES_ARRAY.search(text, start)
    if match is None:
        return None
    items: list[Any] = []
    pos = match.end()
    while True:
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
        try:
            item, pos = decoder.raw_decode(text, pos)
        except ValueError:
            return {"cues": items}
        items.append(item)

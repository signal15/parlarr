"""Remote OpenAI-compatible transcription: whisper.cpp ``whisper-server``, speaches, OpenAI."""

import asyncio
import json
import os
import random
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx2

from parlarr.core import http
from parlarr.core.health import CheckResult
from parlarr.core.languages import get_language
from parlarr.core.paths import map_to_remote
from parlarr.core.redact import redact, register_secret
from parlarr.settings.sections.transcription import RemoteTranscriptionConfig
from parlarr.transcribe.base import (
    AudioInput,
    CheckpointFn,
    ProgressFn,
    SegmentFilter,
    TranscriptionError,
    TranscriptionResult,
    apply_filter,
    leaves_local_network,
)
from parlarr.transcribe.parse import parse_verbose_json

RETRIES = 2  # extra attempts after a 429, 5xx, timeout or connection error
RETRY_BACKOFF_S = 2.0  # first delay; doubles per attempt, with jitter; tests set it to 0
RETRY_MAX_DELAY_S = 60.0  # cap for the backoff and for a server's Retry-After
CHECK_TIMEOUT = httpx2.Timeout(15, connect=10)
MAX_RESPONSE_BYTES = 64_000_000  # a verbose_json answer for a whole film is a few MB
_BODY_CHARS = 200  # outbound errors never echo more of a response body (architecture section 7)
_MIME = {".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg"}
_HINTS = {
    401: "the server rejected the API key",
    403: "the server refused the request",
    404: "check the base URL and endpoint path",
    413: "the upload is too large for the server; lower the maximum upload size",
}


class RemoteTranscriber:
    name: Literal["remote_whisper", "local_whisper"] = "remote_whisper"

    def __init__(
        self, config: RemoteTranscriptionConfig, *, segment_filter: SegmentFilter | None = None
    ) -> None:
        self.config = config
        self.max_chunk_bytes = None if config.shared_path else config.max_upload_mb * 1_000_000
        self._root = config.base_url.strip().rstrip("/")
        self._url = self._root + "/" + config.endpoint_path.lstrip("/")
        self._filter = segment_filter
        key = config.api_key.get_secret_value() if config.api_key else ""
        register_secret(key)
        self._client = http.create_client(
            http.OutboundPolicy(allow_link_local=config.allow_link_local),
            timeout=httpx2.Timeout(config.timeout_s, connect=10),
            headers={"Authorization": f"Bearer {key}"} if key else None,
        )

    async def leaves_local_network(self) -> bool:
        return await leaves_local_network(self._root)

    async def check(self) -> CheckResult:
        """GET /health (whisper.cpp, speaches), then /v1/models (OpenAI and most others)."""
        status = 0
        for path in ("/health", "/v1/models"):
            try:
                # Only the status matters: the body is never read, so its size cannot matter.
                async with self._client.stream(
                    "GET", self._root + path, timeout=CHECK_TIMEOUT
                ) as response:
                    pass
            except http.BlockedDestinationError as exc:
                return CheckResult(ok=False, message=f"address not allowed: {exc}")
            except httpx2.HTTPError as exc:
                return CheckResult(ok=False, message=f"cannot reach the server: {_describe(exc)}")
            status = response.status_code
            if status in (401, 403):
                return CheckResult(ok=False, message="the server rejected the API key")
            if response.is_success:
                return CheckResult(
                    ok=True, message="transcription server reachable", details={"probe": path}
                )
        return CheckResult(
            ok=False, message=f"the server answered HTTP {status} on /health and /v1/models"
        )

    async def transcribe(
        self,
        audio: AudioInput,
        *,
        language: str | None,
        progress: ProgressFn,
        checkpoint: CheckpointFn,
    ) -> TranscriptionResult:
        cfg = self.config
        fields = [
            ("model", cfg.model),
            ("response_format", "verbose_json"),
            ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment"),
            ("temperature", str(cfg.temperature)),
        ]
        found = get_language(language) if cfg.language_hint and language else None
        if found and len(found.code) == 2:
            fields.append(("language", found.code))
        if cfg.prompt:
            fields.append(("prompt", cfg.prompt))
        # whisper.cpp prompts every 30-second window with the text it decoded before, so one
        # hallucinated line can repeat to the end of the upload and the filter then empties the
        # chunk. max_context=0 turns that off, but it also silences a prompt, and OpenAI's hosted
        # API documents a fixed field list. An extra field of the same name replaces it.
        extra = cfg.extra_fields
        openai = urlsplit(self._root).hostname == "api.openai.com"
        if not (cfg.prompt or openai or "prompt" in extra or "max_context" in extra):
            fields.append(("max_context", "0"))
        fields += extra.items()
        if audio.path is None:
            if not cfg.shared_path:
                raise TranscriptionError("no audio to upload and shared-path mode is off")
            fields.append((cfg.shared_path_field, self._server_path(audio.source_path)))
        progress(0.0, "transcribing")
        data = await self._post(fields, audio.path, checkpoint)
        transcript = parse_verbose_json(data, offset_ms=audio.start_ms)
        progress(1.0, "transcribed")
        return TranscriptionResult(
            transcript=apply_filter(transcript, self._filter),
            audio_ms=audio.end_ms - audio.start_ms,
            model=cfg.model,
        )

    def _server_path(self, source: Path) -> str:
        """The server's path for source in shared-path mode. The caller passes a path already
        checked with resolve_within against the library roots; this refuses anything that could
        still point the server elsewhere (relative, NUL, a '..' component) or that no configured
        mapping covers, which would show the server Parlarr's own filesystem layout."""
        raw = str(source)
        if "\x00" in raw or not os.path.isabs(raw) or ".." in source.parts:
            raise TranscriptionError("shared-path mode needs an absolute path without '..'")
        mappings = self.config.shared_path_mappings
        if mappings and not any(source.is_relative_to(m.local) for m in mappings):
            raise TranscriptionError(
                "no shared-path mapping covers the file; add one for its library folder"
            )
        return map_to_remote(raw, mappings)

    async def _post(
        self, fields: list[tuple[str, str]], path: Path | None, checkpoint: CheckpointFn
    ) -> Mapping[str, Any]:
        # Every field goes into the multipart body, so shared-path requests (no file) are
        # multipart too. The chunk is read in a thread once (at most max_upload_mb) and reused
        # by the retries.
        files: list[tuple[str, Any]] = [(k, (None, v)) for k, v in fields]
        if path is not None:
            data = await asyncio.to_thread(path.read_bytes)
            files.append(("file", (path.name, data, _MIME.get(path.suffix, "audio/flac"))))
        error = TranscriptionError("no attempt made")
        delay = 0.0
        for attempt in range(RETRIES + 1):
            await checkpoint()
            if attempt:
                await asyncio.sleep(delay)
            delay = _backoff(attempt)
            try:
                async with self._client.stream("POST", self._url, files=files) as response:
                    limit = MAX_RESPONSE_BYTES if response.is_success else _BODY_CHARS * 10
                    body = await _read(response, limit)
            except http.BlockedDestinationError as exc:
                raise TranscriptionError(f"address not allowed: {exc}") from None
            except httpx2.TimeoutException:
                timeout = self.config.timeout_s
                error = TranscriptionError(f"no answer within {timeout} s", retryable=True)
                continue
            except httpx2.TransportError as exc:
                msg = f"cannot reach the transcription server: {_describe(exc)}"
                error = TranscriptionError(msg, retryable=True)
                continue
            if response.is_success:
                return _json(body)
            error = _status_error(response, body)
            if not error.retryable:
                raise error
            delay = max(delay, _retry_after(response))
        raise error

    async def aclose(self) -> None:
        await self._client.aclose()


def _backoff(attempt: int) -> float:
    """Exponential backoff, jittered within its upper half: 1-2 s, then 2-4 s (default)."""
    base = http.clamp_delay(RETRY_BACKOFF_S * 2.0**attempt, RETRY_MAX_DELAY_S)
    return base / 2 + random.uniform(0, base / 2)  # noqa: S311 - jitter, not cryptography


def _retry_after(response: httpx2.Response) -> float:
    """Seconds from a Retry-After header (429/503), capped; 0 when absent or invalid."""
    seconds = http.parse_retry_after(response.headers.get("retry-after")) or 0.0
    return http.clamp_delay(seconds, RETRY_MAX_DELAY_S)


def _describe(exc: Exception) -> str:
    return redact(str(exc)[: _BODY_CHARS * 10] or type(exc).__name__)[:_BODY_CHARS]


async def _read(response: httpx2.Response, limit: int) -> bytes:
    """At most limit + 1 bytes of the (decoded) body: enough to tell that it is oversized."""
    body = bytearray()
    async for part in response.aiter_bytes():
        body += part
        if len(body) > limit:
            break
    return bytes(body[: limit + 1])


def _json(body: bytes) -> Mapping[str, Any]:
    if len(body) > MAX_RESPONSE_BYTES:
        raise TranscriptionError(
            f"the transcription server's answer is larger than {MAX_RESPONSE_BYTES} bytes",
            code="unsupported_response",
        )
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise TranscriptionError(
            "the transcription server did not answer with a JSON object",
            code="unsupported_response",
        )
    return data


def _status_error(response: httpx2.Response, raw: bytes) -> TranscriptionError:
    status = response.status_code
    hint = _HINTS.get(status)
    # Redact before cutting, so a cut cannot leave the start of a secret behind.
    text = raw[: _BODY_CHARS * 10].decode("utf-8", "replace")
    body = redact(text)[:_BODY_CHARS].strip()
    message = f"transcription server answered HTTP {status}"
    message += f" ({hint})" if hint else ""
    message += f": {body}" if body else ""
    return TranscriptionError(message, retryable=status == 429 or status >= 500)

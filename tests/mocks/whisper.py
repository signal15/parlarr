"""OpenAI-compatible transcription mock (docs/design/04-testing.md section 8.2).

Answers verbose_json built from the synthetic timeline. The ``whispercpp`` flavor follows what
whisper.cpp 1.9.6 ``whisper-server`` returns (checked with scripts/verify_whisper_server.py):
English language name, words nested in segments with a leading space, ``probability`` and
``t_dtw``, no ``seek`` or ``compression_ratio``, plus ``detected_language*`` fields, and words
split into sub-word tokens like the real server's (" bon", "jour", ","), so the parser's token
merging runs on every whispercpp answer. ``speaches``
follows its published response model: ISO language code, words nested in segments and repeated
at the top level. ``openai`` follows the OpenAI API reference: English language name, top-level
words without spaces or punctuation, segments without words.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from typing import Any

from starlette.applications import Starlette
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from tests.mocks.base import MockServer, RecordedCall
from tests.synth import timeline

FLAVORS = ("whispercpp", "speaches", "openai")
LANGUAGE_NAMES = {
    "fr": "french",
    "es": "spanish",
    "de": "german",
    "ja": "japanese",
    "en": "english",
}


def tokens(start_ms: int, end_ms: int, word: str, language: str) -> list[tuple[int, int, str]]:
    """whisper.cpp-style tokens of one spaced-script word, sharing its time span: trailing
    punctuation becomes a token of its own and a body of four or more characters splits into a
    spaced head and a continuation token without a leading space."""
    body = word.rstrip("".join(c for c in word if not c.isalnum()))
    if language in timeline.UNSPACED or not body:
        return [(start_ms, end_ms, f" {word}")]
    half = len(body) // 2 if len(body) >= 4 else len(body)
    parts = [f" {body[:half]}", body[half:], word[len(body) :]]
    parts = [p for p in parts if p]
    step = (end_ms - start_ms) // len(parts)
    return [
        (start_ms + i * step, end_ms if i == len(parts) - 1 else start_ms + (i + 1) * step, p)
        for i, p in enumerate(parts)
    ]


def error_body(status: int, message: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": "invalid_request_error", "code": status}}


def audio_duration_ms(data: bytes) -> int | None:
    """Duration of a FLAC (STREAMINFO) or Ogg Opus (last granule position at 48 kHz, minus the
    OpusHead pre-skip) upload."""
    if data[:4] == b"fLaC" and len(data) >= 26:
        # STREAMINFO starts at byte 8: 20-bit sample rate and 36-bit total samples at offset 10.
        bits = int.from_bytes(data[18:26], "big")
        rate, samples = bits >> 44, bits & ((1 << 36) - 1)
        return round(samples * 1000 / rate) if rate else None
    last = data.rfind(b"OggS")
    if data[:4] == b"OggS" and last >= 0 and len(data) >= last + 14:
        (granule,) = struct.unpack_from("<q", data, last + 6)
        head = data.find(b"OpusHead")
        pre_skip = struct.unpack_from("<H", data, head + 10)[0] if head >= 0 else 0
        return round((granule - pre_skip) * 1000 / 48_000)
    return None


class WhisperMock(MockServer):
    def __init__(self, *, api_key: str | None, flavor: str, language: str, path: str) -> None:
        if flavor not in FLAVORS:
            raise ValueError(f"unknown flavor {flavor!r}")
        self.api_key = api_key
        self.flavor = flavor
        self.language = language
        self.overrides: dict[int, str] = {}
        self.drop: set[int] = set()
        self.extra_segments: list[dict[str, Any]] = []
        self.responder: Callable[[RecordedCall], dict[str, Any]] | None = None
        self.max_bytes: int | None = None  # uploads above this answer 413
        self.forms: list[dict[str, Any]] = []  # parsed form fields; uploads as {"filename", "size"}
        routes = [
            Route(path, self._transcribe, methods=["POST"]),
            Route("/inference", self._transcribe, methods=["POST"]),
            Route("/health", lambda r: JSONResponse({"status": "ok"})),
            Route("/v1/models", self._models),
        ]
        super().__init__(Starlette(routes=routes), error_body=error_body)

    def _unauthorized(self, request: Request) -> JSONResponse | None:
        if self.api_key and request.headers.get("authorization") != f"Bearer {self.api_key}":
            body = {
                "error": {
                    "message": "Invalid API key",
                    "type": "invalid_request_error",
                    "code": "invalid_api_key",
                }
            }
            return JSONResponse(body, 401)
        return None

    async def _models(self, request: Request) -> JSONResponse:
        if denied := self._unauthorized(request):
            return denied
        return JSONResponse({"object": "list", "data": [{"id": "whisper-1", "object": "model"}]})

    async def _transcribe(self, request: Request) -> JSONResponse:
        if denied := self._unauthorized(request):
            return denied
        form = await request.form()
        fields: dict[str, Any] = {}
        upload: bytes | None = None
        for key, value in form.multi_items():
            if isinstance(value, UploadFile):
                upload = await value.read()
                record = {"filename": value.filename, "size": len(upload)}
                record["duration_ms"] = audio_duration_ms(upload)  # tells streams apart (#172)
                fields.setdefault(key, []).append(record)
            else:
                fields.setdefault(key, []).append(value)
        await form.close()
        self.forms.append(fields)
        if "model" not in fields:
            return JSONResponse(error_body(400, "model is required"), 400)
        if fields.get("response_format") != ["verbose_json"]:
            return JSONResponse(error_body(400, "response_format must be verbose_json"), 400)
        if ("file" in fields) == ("file_path" in fields):
            return JSONResponse(error_body(400, "send exactly one of file or file_path"), 400)
        if upload is not None and self.max_bytes is not None and len(upload) > self.max_bytes:
            return JSONResponse(error_body(413, "Maximum content size limit exceeded"), 413)
        if self.responder is not None:
            return JSONResponse(self.responder(self.calls[-1]))
        duration = audio_duration_ms(upload) if upload is not None else None
        return JSONResponse(self.verbose_json(duration or timeline.DURATION_MS))

    def verbose_json(self, duration_ms: int, offset_ms: int = 0) -> dict[str, Any]:
        """The canned answer for audio of duration_ms, in the configured flavor. A clip that
        starts offset_ms into the timeline (issue #39) gets the cues that start inside it, timed
        from its start."""
        name = LANGUAGE_NAMES.get(self.language, self.language)
        segments: list[dict[str, Any]] = []
        top_words: list[dict[str, Any]] = []
        for k, (at, until, line) in enumerate(timeline.script(self.language)):
            start, end = at - offset_ms, until - offset_ms
            if k in self.drop or not 0 <= start < duration_ms:
                continue
            if k in self.overrides:
                line = {"text": self.overrides[k], "tokens": self.overrides[k].split()}
            # Words keep their timeline positions; the upload's end cuts the last cue short.
            timed = [
                (s, min(e, duration_ms), text)
                for s, e, text in timeline.words(self.language, start, end, line)
                if s < duration_ms
            ]
            words = [
                {"word": f" {text}", "start": s / 1000, "end": e / 1000, "probability": 0.9}
                for s, e, text in timed
            ]
            if end > duration_ms:
                end = duration_ms
                line = {**line, "text": "".join(w["word"] for w in words).strip()}
            seg: dict[str, Any] = {
                "id": len(segments),
                "seek": 0,
                "start": start / 1000,
                "end": end / 1000,
                "text": f" {line['text']}",
                "tokens": [],
                "temperature": 0.0,
                "avg_logprob": -0.25,
                "compression_ratio": 1.3,
                "no_speech_prob": 0.02,
            }
            if self.flavor == "openai":
                top_words += [
                    {"word": w["word"].strip(), "start": w["start"], "end": w["end"]} for w in words
                ]
            elif self.flavor == "whispercpp":
                del seg["compression_ratio"], seg["seek"]
                seg["words"] = [
                    {
                        "word": t,
                        "start": ts / 1000,
                        "end": te / 1000,
                        "probability": 0.9,
                        "t_dtw": -1,
                    }
                    for s, e, text in timed
                    for ts, te, t in tokens(s, e, text, self.language)
                ]
            else:  # speaches repeats the nested words at the top level
                seg["words"] = words
                top_words += words
            segments.append(seg)
        segments += self.extra_segments
        doc: dict[str, Any] = {
            "task": "transcribe",
            "language": self.language if self.flavor == "speaches" else name,
            "duration": duration_ms / 1000,
            "text": "".join(s["text"] for s in segments),
            "segments": segments,
        }
        if self.flavor != "whispercpp":
            doc["words"] = top_words
        if self.flavor == "whispercpp":
            doc |= {"detected_language": name, "detected_language_probability": 0.99}
        return doc


def create_app(
    *,
    api_key: str | None = None,
    flavor: str = "whispercpp",
    language: str = "fr",
    path: str = "/v1/audio/transcriptions",
) -> WhisperMock:
    return WhisperMock(api_key=api_key, flavor=flavor, language=language, path=path)

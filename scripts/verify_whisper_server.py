#!/usr/bin/env python3
"""Verify Parlarr's remote transcription client against a real OpenAI-compatible server.

Built for whisper.cpp's ``whisper-server`` (the recommended backend on Apple Silicon); works with
speaches and OpenAI too. ``--local-model`` checks the local faster-whisper backend instead.

    whisper-server -m ggml-tiny.bin --port 8080 --inference-path /v1/audio/transcriptions
    uv run python scripts/verify_whisper_server.py --url http://127.0.0.1:8080
    uv run python scripts/verify_whisper_server.py --local-model ./faster-whisper-tiny

CI (.github/workflows/docker.yml, docs/maintainers/ci.md) runs both against an espeak-ng clip
with ``--expect bonjour``: the server mode against the official whisper.cpp image, the local mode
inside the built Parlarr image.

Without ``--file`` a short invented French sentence is spoken with the macOS ``say`` command
(voice Thomas) into a temporary directory; nothing is written to the repository. The clip goes
through the same steps as a job: ffmpeg extraction to 16 kHz mono FLAC (or Opus), the multipart
upload with verbose_json and word timestamps, and parsing into a Transcript.

Checked against whisper.cpp 1.9.6 (Homebrew) with the ggml tiny multilingual model:
- verbose_json with words nested in segments: ``word`` (sub-word tokens with a leading space
  only at word starts, punctuation as separate tokens), ``start``, ``end``, ``probability``,
  ``t_dtw``; segments carry ``avg_logprob`` and ``no_speech_prob`` but no
  ``compression_ratio``; ``language`` is the English name ("french"). The parser merges the
  tokens into words.
- GET /health answers {"status":"ok"}; there is no /v1/models.
- Without a ``language`` field the server uses its ``-l`` default (English) and translates, so
  keep the language hint on or start the server with ``-l auto``.
- FLAC uploads work; Ogg Opus is refused (HTTP 400 "Invalid request") unless the server is
  started with ``--convert`` (needs ffmpeg on the server).

Exit status: 0 when the server returns timed segments with word timestamps in time order (and
the ``--expect`` word), 1 when the answer lacks them, 2 when the request fails.
"""

import argparse
import asyncio
import itertools
import re
import sys
import tempfile
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from parlarr.core import ffmpeg
from parlarr.core.models import Transcript
from parlarr.settings.sections.transcription import (
    RemoteTranscriptionConfig,
    TranscriptionSettings,
)
from parlarr.transcribe import (
    AudioInput,
    LocalTranscriber,
    RemoteTranscriber,
    TranscriptionError,
    extract_audio,
    remote,
)

SENTENCE = "Bonjour Margaux. On va au marché demain matin ? Oui, et après on prend un café."


def _options(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--url", help="server root, e.g. http://127.0.0.1:8080")
    target.add_argument(
        "--local-model",
        help="check the local faster-whisper backend with this model (a CTranslate2 model "
        "directory, or a model name downloaded into a temporary directory)",
    )
    parser.add_argument("--endpoint-path", default="/v1/audio/transcriptions")
    parser.add_argument("--file", type=Path, help="speech file to send instead of a `say` clip")
    parser.add_argument("--language", default="fr", help="language hint (default fr)")
    parser.add_argument("--model", default="whisper-1")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--format", choices=("flac", "opus"), default="flac")
    parser.add_argument("--timeout", type=int, default=300, help="request timeout in seconds")
    parser.add_argument("--expect", help="fail unless the transcript contains this word")
    return parser.parse_args(argv)


async def _never_stop() -> None:
    return None


async def _speech(workdir: Path) -> Path:
    clip = workdir / "speech.aiff"
    await ffmpeg.run(["say", "-v", "Thomas", "-o", str(clip), SENTENCE], timeout=60)
    return clip


def _fold(text: str) -> str:
    """Lower case without accents, so ``--expect marche`` matches "Marché"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _transcriber(
    opts: argparse.Namespace, models_dir: Path
) -> LocalTranscriber | RemoteTranscriber:
    if opts.local_model:
        # The app's defaults (CPU, int8, beam search, VAD filter), so CI checks what users run.
        defaults = TranscriptionSettings()
        local = defaults.local.model_copy(update={"model": opts.local_model})
        return LocalTranscriber(local, vad=defaults.vad, models_dir=models_dir)
    config = RemoteTranscriptionConfig(
        base_url=opts.url,
        endpoint_path=opts.endpoint_path,
        api_key=SecretStr(opts.api_key) if opts.api_key else None,
        model=opts.model,
        upload_format=opts.format,
        timeout_s=max(30, opts.timeout),
    )
    return RemoteTranscriber(config)


async def verify(opts: argparse.Namespace) -> int:
    raw: list[Mapping[str, Any]] = []
    parse = remote.parse_verbose_json

    def recording_parse(data: Mapping[str, Any], *, offset_ms: int = 0) -> Transcript:
        raw.append(data)
        return parse(data, offset_ms=offset_ms)

    remote.parse_verbose_json = recording_parse
    with tempfile.TemporaryDirectory(prefix="parlarr-verify-") as tmp:
        workdir = Path(tmp)
        transcriber = _transcriber(opts, workdir / "models")
        try:
            check = await transcriber.check()
            print(f"check: ok={check.ok} {check.message} {check.details}")
            source = opts.file or await _speech(workdir)
            info = await ffmpeg.probe(source)
            duration_ms = round(float(info["format"]["duration"]) * 1000)
            audio = await extract_audio(
                source, workdir / f"audio.{opts.format}", stream_index=None, fmt=opts.format
            )
            print(f"upload: {audio.name}, {audio.stat().st_size} bytes, {duration_ms} ms")
            result = await transcriber.transcribe(
                AudioInput(path=audio, source_path=source, start_ms=0, end_ms=duration_ms),
                language=opts.language,
                progress=lambda fraction, message: None,
                checkpoint=_never_stop,
            )
        except TranscriptionError as exc:
            print(f"FAILED ({exc.code}, retryable={exc.retryable}): {exc}", file=sys.stderr)
            return 2
        except ffmpeg.FfmpegError as exc:
            print(f"FAILED preparing the clip: {exc} {exc.stderr}", file=sys.stderr)
            return 2
        finally:
            await transcriber.aclose()
            remote.parse_verbose_json = parse

    if raw:  # the server's response (the local backend parses its own segments)
        data = raw[0]
        segments = data.get("segments") or []
        print("response keys:", sorted(data))
        if segments:
            print("segment keys:", sorted(segments[0]))
            words = segments[0].get("words") or []
            print("word keys:", sorted(words[0]) if words else "(no nested words)")
        print("top-level words:", len(data.get("words") or []))
    transcript = result.transcript
    words = [w for seg in transcript.segments for w in seg.words]
    print(f"language: {transcript.language}  duration: {transcript.duration_ms} ms")
    print(f"segments: {len(transcript.segments)}  words: {len(words)}")
    for seg in transcript.segments:
        print(f"  [{seg.start_ms:>6}-{seg.end_ms:>6}] {seg.text}")
    print("  words:", " ".join(f"{w.text.strip()}@{w.start_ms}" for w in words[:20]))
    ordered = all(a.start_ms <= b.start_ms for a, b in itertools.pairwise(words))
    if not transcript.segments or not words or not ordered:
        print("FAILED: no segments, no word timestamps or words out of order", file=sys.stderr)
        return 1
    text = _fold(" ".join(seg.text for seg in transcript.segments))
    if opts.expect and _fold(opts.expect) not in re.findall(r"\w+", text):
        print(f"FAILED: the transcript does not contain {opts.expect!r}", file=sys.stderr)
        return 1
    print("OK: timed segments with word timestamps")
    return 0


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(verify(_options(argv)))


if __name__ == "__main__":
    sys.exit(main())

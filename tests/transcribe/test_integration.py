"""The transcription flow over a real socket: ffmpeg extraction, chunk planning, upload through
parlarr.core.http (address checks and pinning run for real), parsing and stitching."""

import subprocess
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import SecretStr

from parlarr.core.models import Transcript
from parlarr.settings.sections.transcription import RemoteTranscriptionConfig
from parlarr.transcribe import (
    BYTES_PER_SECOND,
    AudioInput,
    ChunkSpec,
    RemoteTranscriber,
    extract_audio,
    plan_chunks,
    stitch,
)
from tests.mocks.base import RecordedCall
from tests.mocks.whisper import WhisperMock, audio_duration_ms
from tests.synth import timeline

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

KEY = "sk-integration-5678"


def sine(path: Path, seconds: float) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=duration={seconds}",
            str(path),
        ],
        check=True,
    )
    return path


async def no_stop() -> None:
    return None


JITTER_MS = 100  # each chunk's timing bias: neighbours time a shared word 200 ms apart


def window_responder(mock: WhisperMock, chunks: list[ChunkSpec]) -> Any:
    """Answer each upload with the timeline words heard in its chunk, relative to the chunk,
    so neighbouring chunks both report the words in their overlap. No two chunks time a word
    alike: even chunks hear every word JITTER_MS early, odd ones JITTER_MS late, which puts the
    second seam's "m'a" on opposite sides of the overlap midpoint. A word's whisper.cpp tokens
    stay together."""
    full = mock.verbose_json(timeline.DURATION_MS)
    pending = list(chunks)

    def respond(call: RecordedCall) -> dict[str, Any]:
        spec = pending.pop(0)
        shift = JITTER_MS / 1000 * (1 if spec.index % 2 else -1)
        lo, hi = spec.start_ms / 1000, spec.end_ms / 1000
        segments = []
        for seg in full["segments"]:
            groups: list[list[dict[str, Any]]] = []
            for token in seg["words"]:
                if token["word"][0].isspace() or not groups:
                    groups.append([])
                groups[-1].append(token)
            words = []
            for group in groups:
                if lo <= group[0]["start"] + shift < hi:
                    words += [
                        {
                            **t,
                            "start": round(t["start"] + shift - lo, 3),
                            "end": round(min(t["end"] + shift, hi) - lo, 3),
                        }
                        for t in group
                    ]
            if words:
                text = "".join(w["word"] for w in words)
                segments.append(
                    {
                        **seg,
                        "start": words[0]["start"],
                        "end": words[-1]["end"],
                        "text": text,
                        "words": words,
                    }
                )
        return {"language": "french", "duration": hi - lo, "segments": segments}

    return respond


async def test_three_chunk_upload_is_stitched_without_duplicates(
    whisper_mock: WhisperMock, whisper_url: str, tmp_path: Path
) -> None:
    video = sine(tmp_path / "video.mkv", 60)
    overlap_ms = 5000
    bps = BYTES_PER_SECOND["flac"]
    chunks = plan_chunks(
        60_000, bytes_per_second=bps, max_bytes=int(25 * bps), overlap_ms=overlap_ms
    )
    assert len(chunks) == 3
    whisper_mock.api_key = KEY
    whisper_mock.responder = window_responder(whisper_mock, chunks)
    transcriber = RemoteTranscriber(
        RemoteTranscriptionConfig(base_url=whisper_url, api_key=SecretStr(KEY))
    )
    assert (await transcriber.check()).ok
    parts: list[tuple[ChunkSpec, Transcript]] = []
    for spec in chunks:
        path = await extract_audio(
            video, tmp_path / f"chunk_{spec.index:03}.flac", stream_index=None, fmt="flac",
            start_ms=spec.start_ms, end_ms=spec.end_ms,
        )  # fmt: skip
        assert path.stat().st_size <= 25 * bps
        audio = AudioInput(path=path, source_path=video, start_ms=spec.start_ms, end_ms=spec.end_ms)
        result = await transcriber.transcribe(
            audio, language="fr", progress=lambda f, m: None, checkpoint=no_stop
        )
        parts.append((spec, result.transcript))
    await transcriber.aclose()

    uploads = whisper_mock.calls_to("POST", "/v1/audio/transcriptions")
    assert len(uploads) == 3
    assert all(call.headers["authorization"] == f"Bearer {KEY}" for call in uploads)
    # The overlaps really were transcribed twice.
    assert sum(len(t.segments) for _, t in parts) > timeline.CUE_COUNT

    stitched = stitch(parts, overlap_ms=overlap_ms)
    words = [(w.start_ms, w.text.strip()) for s in stitched.segments for w in s.words]
    starts = [start for start, _ in words]
    assert starts == sorted(starts)
    expected = [
        (start, text)
        for cue_start, cue_end, line in timeline.script("fr")
        for start, _, text in timeline.words("fr", cue_start, cue_end, line)
    ]
    # Every word exactly once (whisper.cpp tokens merged), timed by one of the two chunks.
    assert [text for _, text in words] == [text for _, text in expected]
    assert all(
        abs(abs(got - want) - JITTER_MS) <= 1
        for (got, _), (want, _) in zip(words, expected, strict=True)
    )
    assert stitched.language == "fr"
    assert stitched.duration_ms == 60_000


@pytest.mark.parametrize("fmt", ["flac", "opus"])
async def test_mock_reads_the_upload_duration(
    whisper_mock: WhisperMock, whisper_url: str, tmp_path: Path, fmt: Literal["flac", "opus"]
) -> None:
    video = sine(tmp_path / "video.mkv", 6.5)
    path = await extract_audio(video, tmp_path / f"a.{fmt}", stream_index=None, fmt=fmt)
    assert audio_duration_ms(path.read_bytes()) == pytest.approx(6500, abs=30)
    transcriber = RemoteTranscriber(
        RemoteTranscriptionConfig(base_url=whisper_url, upload_format=fmt)
    )
    result = await transcriber.transcribe(
        AudioInput(path=path, source_path=video, start_ms=0, end_ms=6500),
        language="fr", progress=lambda f, m: None, checkpoint=no_stop,
    )  # fmt: skip
    await transcriber.aclose()
    # Cues start at 1, 3, 5 and 7 s: the one at 7 s is beyond the 6.5 s upload.
    assert [s.start_ms for s in result.transcript.segments] == [1000, 3000, 5000]
    (form,) = whisper_mock.forms
    assert form["file"][0]["filename"] == f"a.{fmt}"

import array
import sys
import types
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, ClassVar

import pytest

from parlarr.core import ffmpeg
from parlarr.core.models import TranscriptSegment
from parlarr.settings.sections.transcription import LocalTranscriptionConfig
from parlarr.transcribe import AudioInput, LocalTranscriber, TranscriptionError, local

pytestmark = pytest.mark.anyio


def ns(**kwargs: Any) -> types.SimpleNamespace:
    return types.SimpleNamespace(**kwargs)


SEGMENTS = [
    ns(
        start=0.5,
        end=1.7,
        text=" Bonjour Inès.",
        avg_logprob=-0.2,
        no_speech_prob=0.01,
        compression_ratio=1.1,
        words=[
            ns(word=" Bonjour", start=0.5, end=1.0, probability=0.9),
            ns(word=" Inès.", start=1.0, end=1.7, probability=0.8),
        ],
    ),
    ns(
        start=2.0,
        end=3.0,
        text=" Amara.org",
        avg_logprob=-0.9,
        no_speech_prob=0.5,
        compression_ratio=1.0,
        words=None,
    ),
]


class FakeModel:
    instances: ClassVar[list[FakeModel]] = []
    fail_with: ClassVar[Exception | None] = None

    def __init__(self, model: str, **kwargs: Any) -> None:
        if FakeModel.fail_with is not None:
            raise FakeModel.fail_with
        self.model, self.kwargs = model, kwargs
        self.calls: list[tuple[Any, dict[str, Any]]] = []
        FakeModel.instances.append(self)

    def transcribe(self, audio: Any, **kwargs: Any) -> tuple[Iterator[Any], Any]:
        self.calls.append((audio, kwargs))
        return iter(SEGMENTS), ns(language="fr", duration=4.0)


@pytest.fixture
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> type[FakeModel]:
    module = types.ModuleType("faster_whisper")
    module.__dict__.update(WhisperModel=FakeModel, __version__="9.9.9")
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    FakeModel.instances = []
    FakeModel.fail_with = None

    async def decode(path: Path) -> str:
        return f"samples of {path.name}"

    monkeypatch.setattr(local, "_decode", decode)
    return FakeModel


def transcriber(tmp_path: Path, **kwargs: Any) -> LocalTranscriber:
    cfg = LocalTranscriptionConfig(model="tiny", cpu_threads=2, beam_size=3)
    kwargs.setdefault("vad", True)
    return LocalTranscriber(cfg, models_dir=tmp_path / "models", **kwargs)


async def no_stop() -> None:
    return None


def audio(tmp_path: Path, start_ms: int = 0) -> AudioInput:
    return AudioInput(
        path=tmp_path / "chunk.flac",
        source_path=tmp_path / "v.mkv",
        start_ms=start_ms,
        end_ms=start_ms + 4000,
    )


async def test_extra_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import raises ImportError
    t = transcriber(tmp_path)
    for call in (
        t.check(),
        t.transcribe(
            audio(tmp_path), language="fr", progress=lambda f, m: None, checkpoint=no_stop
        ),
    ):
        with pytest.raises(TranscriptionError) as info:
            await call
        assert (info.value.code, info.value.retryable) == ("extra_missing", False)


async def test_check_does_not_load_the_model(fake_whisper: type[FakeModel], tmp_path: Path) -> None:
    result = await transcriber(tmp_path).check()
    assert result.ok and "9.9.9" in result.message
    assert result.details == {"model": "tiny", "device": "cpu", "computeType": "int8"}
    assert fake_whisper.instances == []


async def test_transcribes_with_settings_and_absolute_times(
    fake_whisper: type[FakeModel], tmp_path: Path
) -> None:
    progress: list[float] = []
    stops: list[int] = []

    async def checkpoint() -> None:
        stops.append(1)

    t = transcriber(tmp_path)
    result = await t.transcribe(
        audio(tmp_path, 60_000),
        language="French",
        progress=lambda f, m: progress.append(f),
        checkpoint=checkpoint,
    )
    (model,) = fake_whisper.instances
    assert model.model == "tiny"
    assert model.kwargs == {
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": 2,
        "download_root": str(tmp_path / "models"),
    }
    assert (tmp_path / "models").is_dir()
    ((samples, kwargs),) = model.calls
    assert samples == "samples of chunk.flac"
    assert kwargs == {
        "language": "fr",
        "beam_size": 3,
        "vad_filter": True,
        "word_timestamps": True,
        "condition_on_previous_text": False,  # issue #15: no repeated line through the film
    }
    transcript = result.transcript
    assert (transcript.language, transcript.duration_ms, result.audio_ms, result.model) == (
        "fr",
        4000,
        4000,
        "tiny",
    )
    first, second = transcript.segments
    assert (first.start_ms, first.text, first.compression_ratio) == (60_500, "Bonjour Inès.", 1.1)
    assert [(w.start_ms, w.text) for w in first.words] == [(60_500, " Bonjour"), (61_000, " Inès.")]
    assert second.words == []
    assert progress == [0.0, 1.7 / 4, 3.0 / 4, 1.0]
    assert len(stops) == 4  # before loading, after decoding, after each segment

    await t.transcribe(
        audio(tmp_path), language=None, progress=lambda f, m: None, checkpoint=no_stop
    )
    assert len(fake_whisper.instances) == 1  # the model is loaded once
    assert model.calls[1][1]["language"] is None
    await t.aclose()


async def test_lesson5_hallucination_hook_applied_locally(
    fake_whisper: type[FakeModel], tmp_path: Path
) -> None:
    def hook(segments: Sequence[TranscriptSegment]) -> list[TranscriptSegment]:
        return [s for s in segments if "amara" not in s.text.lower()]

    t = transcriber(tmp_path, vad=False, segment_filter=hook)
    result = await t.transcribe(
        audio(tmp_path), language="fr", progress=lambda f, m: None, checkpoint=no_stop
    )
    assert [s.text for s in result.transcript.segments] == ["Bonjour Inès."]
    assert fake_whisper.instances[0].calls[0][1]["vad_filter"] is False


async def test_a_cancelled_job_stops_between_segments(
    fake_whisper: type[FakeModel], tmp_path: Path
) -> None:
    class Stop(Exception):
        pass

    calls: list[int] = []

    async def checkpoint() -> None:
        calls.append(1)
        if len(calls) == 3:  # after the first segment
            raise Stop

    with pytest.raises(Stop):
        await transcriber(tmp_path).transcribe(
            audio(tmp_path), language="fr", progress=lambda f, m: None, checkpoint=checkpoint
        )


async def test_library_errors_become_transcription_errors(
    fake_whisper: type[FakeModel], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_whisper.fail_with = RuntimeError("no such model")
    with pytest.raises(TranscriptionError, match="cannot load faster-whisper model 'tiny'") as info:
        await transcriber(tmp_path).transcribe(
            audio(tmp_path), language="fr", progress=lambda f, m: None, checkpoint=no_stop
        )
    assert info.value.code == "transcription_failed"

    def broken(self: FakeModel, samples: Any, **kwargs: Any) -> Any:
        raise ValueError("bad audio")

    fake_whisper.fail_with = None
    monkeypatch.setattr(FakeModel, "transcribe", broken)
    with pytest.raises(TranscriptionError, match="local transcription failed: bad audio"):
        await transcriber(tmp_path).transcribe(
            audio(tmp_path), language="fr", progress=lambda f, m: None, checkpoint=no_stop
        )


@pytest.mark.usefixtures("ffmpeg")
async def test_decode_gives_16khz_mono_float_samples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # numpy comes with the local-whisper extra, which CI does not install: a stand-in that reads
    # the buffer with the stdlib checks the real ffmpeg output format all the same.
    fake = ns(float32="float32", frombuffer=lambda buf, dtype: (dtype, array.array("f", buf)))
    monkeypatch.setitem(sys.modules, "numpy", fake)
    clip = tmp_path / "one.wav"
    tone = ["-f", "lavfi", "-i", "sine=duration=1.5", str(clip)]
    await ffmpeg.run(["ffmpeg", "-nostdin", "-loglevel", "error", *tone], timeout=30)
    dtype, samples = await local._decode(clip)
    assert dtype == "float32"
    assert abs(len(samples) - 24_000) <= 200  # 1.5 s at 16 kHz (no approx: numpy is faked)
    assert 0 < max(map(abs, samples)) <= 1

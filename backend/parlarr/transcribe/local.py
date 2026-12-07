"""Local transcription with faster-whisper (optional extra ``local-whisper``)."""

import asyncio
import importlib
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

from parlarr.core import ffmpeg
from parlarr.core.health import CheckResult
from parlarr.core.languages import get_language
from parlarr.settings.sections.transcription import LocalTranscriptionConfig
from parlarr.transcribe.audio import file_arg
from parlarr.transcribe.base import (
    AudioInput,
    CheckpointFn,
    ProgressFn,
    SegmentFilter,
    TranscriptionError,
    TranscriptionResult,
    apply_filter,
)
from parlarr.transcribe.parse import parse_verbose_json

DECODE_TIMEOUT_S = 1800


def _faster_whisper() -> ModuleType:
    try:
        return importlib.import_module("faster_whisper")
    except ImportError:
        raise TranscriptionError(
            "local transcription needs the 'local-whisper' extra (faster-whisper)",
            code="extra_missing",
        ) from None


async def _decode(path: Path) -> Any:
    """16 kHz mono float32 samples, decoded by ffmpeg like every other media read.

    faster-whisper's own decoder needs a PyAV release older than the one its dependency range
    resolves to (1.2.1 passes ``metadata_errors``, which PyAV 19 no longer accepts); passing an
    array avoids PyAV.
    """
    numpy = importlib.import_module("numpy")  # installed with faster-whisper
    args = [ffmpeg.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", file_arg(path)]
    args += ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    result = await ffmpeg.run(args, timeout=DECODE_TIMEOUT_S)
    return numpy.frombuffer(result.stdout, dtype=numpy.float32)


def _as_dict(seg: Any) -> dict[str, Any]:
    """A faster-whisper Segment in verbose_json form, so one parser handles every backend."""
    return {
        "start": seg.start,
        "end": seg.end,
        "text": seg.text,
        "avg_logprob": seg.avg_logprob,
        "no_speech_prob": seg.no_speech_prob,
        "compression_ratio": seg.compression_ratio,
        "words": [
            {"word": w.word, "start": w.start, "end": w.end, "probability": w.probability}
            for w in seg.words or []
        ],
    }


async def _in_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except Exception as exc:
        raise TranscriptionError(f"local transcription failed: {exc}") from exc


class LocalTranscriber:
    name: Literal["remote_whisper", "local_whisper"] = "local_whisper"
    max_chunk_bytes: int | None = None

    def __init__(
        self,
        config: LocalTranscriptionConfig,
        *,
        vad: bool,
        models_dir: Path,
        segment_filter: SegmentFilter | None = None,
    ) -> None:
        self.config = config
        self.vad = vad
        self.models_dir = models_dir
        self._filter = segment_filter
        self._model: Any = None

    async def leaves_local_network(self) -> bool:
        return False

    async def check(self) -> CheckResult:
        """Raises ``TranscriptionError(code="extra_missing")`` without faster-whisper. The model
        is not loaded here: the first transcription downloads it."""
        module = _faster_whisper()
        cfg = self.config
        return CheckResult(
            ok=True,
            message=f"faster-whisper {getattr(module, '__version__', '?')} is installed",
            details={"model": cfg.model, "device": cfg.device, "computeType": cfg.compute_type},
        )

    async def _load(self) -> Any:
        if self._model is None:
            module = _faster_whisper()
            cfg = self.config

            def load() -> Any:
                self.models_dir.mkdir(parents=True, exist_ok=True)
                return module.WhisperModel(
                    cfg.model,
                    device=cfg.device,
                    compute_type=cfg.compute_type,
                    cpu_threads=cfg.cpu_threads,
                    download_root=str(self.models_dir),
                )

            try:
                self._model = await asyncio.to_thread(load)
            except Exception as exc:
                msg = f"cannot load faster-whisper model {cfg.model!r}: {exc}"
                raise TranscriptionError(msg) from exc
        return self._model

    async def transcribe(
        self,
        audio: AudioInput,
        *,
        language: str | None,
        progress: ProgressFn,
        checkpoint: CheckpointFn,
    ) -> TranscriptionResult:
        await checkpoint()
        progress(0.0, "loading model")
        model = await self._load()
        samples = await _decode(audio.path or audio.source_path)
        await checkpoint()
        found = get_language(language) if language else None
        segments, info = await _in_thread(
            model.transcribe,
            samples,
            language=found.code if found and len(found.code) == 2 else None,
            beam_size=self.config.beam_size,
            vad_filter=self.vad,
            word_timestamps=True,
            # The default (True) lets one hallucinated line repeat through the rest of the film.
            condition_on_previous_text=False,
        )
        total_s = info.duration or (audio.end_ms - audio.start_ms) / 1000
        raw: list[dict[str, Any]] = []
        # The segment generator decodes lazily: one thread hop per segment keeps the event loop
        # free and lets a cancelled job stop between segments.
        while (seg := await _in_thread(next, segments, None)) is not None:
            raw.append(_as_dict(seg))
            progress(min(1.0, seg.end / total_s) if total_s else 0.0, "transcribing")
            await checkpoint()
        data = {"language": info.language, "duration": info.duration, "segments": raw}
        transcript = parse_verbose_json(data, offset_ms=audio.start_ms)
        progress(1.0, "transcribed")
        return TranscriptionResult(
            transcript=apply_filter(transcript, self._filter),
            audio_ms=audio.end_ms - audio.start_ms,
            model=self.config.model,
        )

    async def aclose(self) -> None:
        self._model = None

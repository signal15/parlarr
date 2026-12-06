"""Speech-to-text backends that turn audio into word-timed transcripts: remote OpenAI-compatible
servers by default and local faster-whisper as an optional extra.
"""

from pathlib import Path

from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.transcribe.audio import BYTES_PER_SECOND, extract_audio
from parlarr.transcribe.base import (
    AudioInput,
    CheckpointFn,
    ProgressFn,
    SegmentFilter,
    Transcriber,
    TranscriptionError,
    TranscriptionResult,
    leaves_local_network,
)
from parlarr.transcribe.chunking import ChunkSpec, plan_chunks, stitch
from parlarr.transcribe.local import LocalTranscriber
from parlarr.transcribe.parse import parse_verbose_json
from parlarr.transcribe.remote import RemoteTranscriber

__all__ = [
    "BYTES_PER_SECOND",
    "AudioInput",
    "CheckpointFn",
    "ChunkSpec",
    "LocalTranscriber",
    "ProgressFn",
    "RemoteTranscriber",
    "SegmentFilter",
    "Transcriber",
    "TranscriptionError",
    "TranscriptionResult",
    "build_transcriber",
    "extract_audio",
    "leaves_local_network",
    "parse_verbose_json",
    "plan_chunks",
    "stitch",
]


def build_transcriber(
    settings: TranscriptionSettings,
    *,
    models_dir: Path,
    segment_filter: SegmentFilter | None = None,
) -> Transcriber | None:
    """None if backend == "none" or remote base_url is empty. Local raises
    TranscriptionError(code="extra_missing") from check()/transcribe() when faster-whisper is not
    installed. ``segment_filter`` (the hallucination hook) is applied to every result."""
    if settings.backend == "remote" and settings.remote.base_url.strip():
        return RemoteTranscriber(settings.remote, segment_filter=segment_filter)
    if settings.backend == "local":
        return LocalTranscriber(
            settings.local, vad=settings.vad, models_dir=models_dir, segment_filter=segment_filter
        )
    return None

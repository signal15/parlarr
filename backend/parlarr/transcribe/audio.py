"""Audio extraction for transcription: 16 kHz mono FLAC or Opus via ffmpeg."""

from pathlib import Path
from typing import Literal

from parlarr.core import ffmpeg

# Upper bounds of the encoded size, for chunk planning: 16-bit FLAC never exceeds raw PCM
# (32 000 B/s) by more than its frame headers; constrained-VBR Opus at 32 kb/s plus Ogg pages.
BYTES_PER_SECOND: dict[str, float] = {"flac": 34_000, "opus": 5_000}

_CODEC = {
    "flac": ["-c:a", "flac", "-sample_fmt", "s16"],
    "opus": [
        "-c:a",
        "libopus",
        "-b:a",
        "32k",
        "-vbr",
        "constrained",
        "-application",
        "voip",
        "-f",
        "ogg",
    ],
}


def file_arg(path: Path) -> str:
    """A file argument ffmpeg cannot mistake for an option (a file named "-y.mkv")."""
    return str(path) if path.is_absolute() else f"./{path}"


async def extract_audio(
    video: Path,
    out: Path,
    *,
    stream_index: int | None,
    fmt: Literal["flac", "opus"],
    start_ms: int = 0,
    end_ms: int | None = None,
    timeout: float = 1800,
) -> Path:
    """ffmpeg -> 16 kHz mono FLAC or Opus (32 kb/s).

    ``stream_index`` is the absolute stream index ffprobe reports; ``None`` takes the first
    audio stream. ``start_ms``/``end_ms`` cut a chunk out of the video.
    """
    args = [ffmpeg.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    if start_ms:
        args += ["-ss", f"{start_ms / 1000:.3f}"]
    args += ["-i", file_arg(video)]
    if end_ms is not None:
        args += ["-t", f"{(end_ms - start_ms) / 1000:.3f}"]
    stream = "0:a:0" if stream_index is None else f"0:{stream_index}"
    args += ["-map", stream, "-vn", "-sn", "-dn", "-map_metadata", "-1", "-ac", "1", "-ar", "16000"]
    args += [*_CODEC[fmt], file_arg(out)]
    await ffmpeg.run(args, timeout=timeout)
    return out

"""Extraction of embedded text subtitle tracks with ffmpeg."""

import asyncio
import os
from pathlib import Path

from parlarr.core import ffmpeg
from parlarr.sources.models import SourceError
from parlarr.sources.probe import IMAGE_CODECS, ffmpeg_error


async def extract_text_track(
    video_path: Path, stream_index: int, out_dir: Path, *, timeout: float = 900
) -> Path:
    """ffmpeg -map 0:<i> to .ass (ass/ssa) or .srt (others); returns the file."""
    try:
        streams = (await ffmpeg.probe(video_path, timeout=min(timeout, 60)))["streams"]
    except ValueError as exc:  # ffprobe printed something that is not JSON
        raise SourceError(
            "unreadable", f"cannot probe {video_path.name}: bad ffprobe output"
        ) from exc
    except ffmpeg.FfmpegError as exc:
        raise ffmpeg_error(
            exc, f"cannot probe {video_path.name}", code="unreadable", hide=[video_path.parent]
        ) from exc
    stream = next((s for s in streams if s.get("index") == stream_index), None)
    if stream is None or stream.get("codec_type") != "subtitle":
        raise SourceError("unreadable", f"stream {stream_index} is not a subtitle track")
    codec = stream.get("codec_name")
    if codec in IMAGE_CODECS:
        raise SourceError("unreadable", f"stream {stream_index} is an image track ({codec})")
    is_ass = codec in ("ass", "ssa")
    out = out_dir / f"track{stream_index}.{'ass' if is_ass else 'srt'}"
    await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
    # The file: prefix stops a name such as "concat:a|b" being read as an ffmpeg protocol;
    # -copyts keeps cue times when the file starts below zero (AAC priming), which older ffmpeg
    # releases would otherwise shift.
    args = [ffmpeg.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    args += ["-copyts", "-i", "file:" + os.fspath(video_path), "-map", f"0:{stream_index}"]
    args += [
        "-c:s",
        "copy" if codec == "ass" else "ass" if is_ass else "srt",
        "file:" + os.fspath(out),
    ]
    try:
        await ffmpeg.run(args, timeout=timeout)
    except ffmpeg.FfmpegError as exc:
        raise ffmpeg_error(
            exc, f"cannot extract stream {stream_index}", hide=[video_path.parent, out_dir]
        ) from exc
    return out

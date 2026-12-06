"""ffprobe streams plus sidecar discovery into a ``ProbeResult``."""

import asyncio
import math
import os
import re
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from parlarr.core import ffmpeg
from parlarr.core.languages import get_language
from parlarr.sources.models import ProbeResult, SourceError, TrackInfo, TrackKind
from parlarr.sources.sidecars import discover_sidecars

IMAGE_CODECS = frozenset({"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"})
_HEARING_IMPAIRED_TITLE = re.compile(r"\b(?:SDH|CC|HI)\b", re.IGNORECASE)


def ffmpeg_error(
    exc: ffmpeg.FfmpegError, what: str, *, code: str = "ffmpeg_failed", hide: Collection[Path] = ()
) -> SourceError:
    """A ``SourceError`` for a failed ffmpeg/ffprobe/tesseract call; timeouts are retryable.
    The folders in ``hide`` are removed from the tool's message (errors never show full paths)."""
    if exc.returncode is None and "timed out" in str(exc):
        return SourceError("ffmpeg_failed", f"{what}: {exc}", retryable=True)
    detail = (exc.stderr.strip().splitlines()[-1:] or [str(exc)])[0]
    for folder in hide:
        detail = detail.replace(os.fspath(folder) + os.sep, "")
    return SourceError(code, f"{what}: {detail}")


def _tag(tags: Mapping[str, str], name: str) -> str | None:
    """Tag value by case-insensitive name, also matching mkvmerge's ``NAME-eng`` variants."""
    for key, value in tags.items():
        upper = key.upper()
        if upper == name or upper.startswith(name + "-"):
            return value
    return None


def _whole_ms(seconds: float) -> int | None:
    """Milliseconds, or None for inf/nan from a hostile tag ("1e400", or "1e306" * 1000)."""
    ms = seconds * 1000
    return round(ms) if math.isfinite(ms) else None


def _ms(seconds: object) -> int | None:
    try:
        return _whole_ms(float(str(seconds)))
    except ValueError, OverflowError:
        return None


def _clock_ms(value: str | None) -> int | None:
    """Matroska ``DURATION`` tags look like ``00:01:00.000000000``."""
    if not value or value.count(":") != 2:
        return None
    hours, minutes, seconds = value.split(":")
    try:
        return _whole_ms(int(hours) * 3600 + int(minutes) * 60 + float(seconds))
    except ValueError, OverflowError:  # >4300 digits; an int too large for a float
        return None


def _track(stream: Mapping[str, Any]) -> TrackInfo | None:
    try:
        kind = TrackKind(str(stream.get("codec_type")))
    except ValueError:
        return None  # attachments and data streams
    tags = stream.get("tags", {})
    disposition = stream.get("disposition", {})
    raw_language = _tag(tags, "LANGUAGE")
    language = get_language(raw_language) if raw_language else None
    title = _tag(tags, "TITLE")
    codec = stream.get("codec_name") or "unknown"
    is_image = kind is TrackKind.SUBTITLE and codec in IMAGE_CODECS
    frames = _tag(tags, "NUMBER_OF_FRAMES")
    return TrackInfo(
        index=stream["index"],
        kind=kind,
        codec=codec,
        language=language.code if language else None,
        raw_language=raw_language,
        title=title,
        forced=bool(disposition.get("forced")),
        default=bool(disposition.get("default")),
        hearing_impaired=bool(disposition.get("hearing_impaired"))
        or bool(title and _HEARING_IMPAIRED_TITLE.search(title)),
        is_text=kind is TrackKind.SUBTITLE and not is_image,
        is_image=is_image,
        channels=stream.get("channels"),
        duration_ms=_ms(stream["duration"])
        if "duration" in stream
        else _clock_ms(_tag(tags, "DURATION")),
        # At most 9 digits: int() refuses strings over 4300 digits, and no track has a billion cues.
        cue_count_hint=int(frames)
        if frames and len(frames) <= 9 and frames.isascii() and frames.isdigit()
        else None,
    )


def _stat(video_path: Path) -> tuple[str, os.stat_result]:
    if not video_path.is_file():
        raise SourceError("file_missing", f"{video_path.name} does not exist")
    return str(video_path.resolve()), video_path.stat()


async def probe(
    video_path: Path, *, sidecar_exclude: Collection[str] = (), timeout: float = 60
) -> ProbeResult:
    """ffprobe streams + sidecar discovery; raises SourceError(code="file_missing") if absent."""
    resolved, stat = await asyncio.to_thread(_stat, video_path)
    try:
        data = await ffmpeg.probe(video_path, timeout=timeout)
    except ValueError as exc:  # ffprobe printed something that is not JSON
        raise SourceError(
            "unreadable", f"cannot probe {video_path.name}: bad ffprobe output"
        ) from exc
    except ffmpeg.FfmpegError as exc:
        raise ffmpeg_error(
            exc, f"cannot probe {video_path.name}", code="unreadable", hide=[video_path.parent]
        ) from exc
    fmt = data.get("format", {})
    return ProbeResult(
        video_path=resolved,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        duration_ms=_ms(fmt["duration"]) if "duration" in fmt else None,
        format_name=fmt.get("format_name"),
        tracks=[t for s in data.get("streams", []) if (t := _track(s)) is not None],
        sidecars=await asyncio.to_thread(discover_sidecars, video_path, exclude=sidecar_exclude),
    )

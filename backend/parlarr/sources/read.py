"""Reading text subtitles (embedded or sidecar) into ``SourceCue`` lists with pysubs2."""

import asyncio
import re
from pathlib import Path

import pysubs2

from parlarr.core.models import SourceCue
from parlarr.sources.extract import extract_text_track
from parlarr.sources.models import ProbeResult, SourceError, TrackRef

_DRAWING = re.compile(r"\\p[1-9]")  # ASS vector drawings carry no dialogue
_MICRODVD_FPS = 23.976  # MicroDVD files that do not declare their frame rate
# Files beyond these limits are rejected as unreadable (01-architecture §12, SEC-37): no real
# subtitle track comes close, and parsing a hostile one would hold a worker for long.
MAX_SUBTITLE_BYTES = 10 * 1024 * 1024
MAX_CUES = 20_000


def _load(raw: bytes, name: str) -> pysubs2.SSAFile:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        try:
            try:
                return pysubs2.SSAFile.from_string(text)
            except pysubs2.exceptions.UnknownFPSError:
                return pysubs2.SSAFile.from_string(text, fps=_MICRODVD_FPS)
        except (pysubs2.exceptions.Pysubs2Error, ValueError) as exc:
            raise SourceError("unreadable", f"cannot read {name}: {exc}") from exc
    raise SourceError("unreadable", f"cannot decode {name} as UTF-8 or Windows-1252")


def read_subtitle_file(path: Path) -> list[SourceCue]:
    """pysubs2 load (utf-8-sig, then cp1252 fallback); strip override tags; \\N -> \\n; drop
    empty; sort; reindex 0..n-1. Files over ``MAX_SUBTITLE_BYTES`` or ``MAX_CUES`` events are
    unreadable."""
    try:
        if path.stat().st_size > MAX_SUBTITLE_BYTES:
            raise SourceError("unreadable", f"{path.name} is larger than 10 MB")
        raw = path.read_bytes()
    except OSError as exc:
        raise SourceError("unreadable", f"cannot read {path.name}: {exc.strerror}") from exc
    if not raw.strip():
        return []  # ffmpeg writes an empty file for a track without cues
    events = _load(raw, path.name).events
    if len(events) > MAX_CUES:
        raise SourceError("unreadable", f"{path.name} has more than {MAX_CUES} cues")
    cues: list[tuple[int, int, str]] = []
    for event in events:
        if event.is_comment or _DRAWING.search(event.text) or event.end <= event.start:
            continue
        lines = (line.strip() for line in event.plaintext.splitlines())
        text = "\n".join(line for line in lines if line)
        if text:
            cues.append((max(0, event.start), event.end, text))
    cues.sort()
    return [SourceCue(index=i, start_ms=a, end_ms=b, text=t) for i, (a, b, t) in enumerate(cues)]


def ref_path(ref: TrackRef, probe: ProbeResult, work_dir: Path) -> Path:
    """The resolved file of a sidecar or Bazarr reference. References can come from the API, so
    a sidecar must be one the probe found and a Bazarr download must sit in the job's work
    folder; anything else is unreadable."""
    if ref.path is None:
        raise SourceError("unreadable", f"{ref.origin} reference without a path")
    path = Path(ref.path).resolve()
    if ref.origin == "sidecar":
        allowed = any(path == Path(s.path) for s in probe.sidecars)
    else:
        allowed = path.is_relative_to(work_dir.resolve())
    if not allowed:
        raise SourceError("unreadable", f"{path.name} is not a subtitle of this video")
    if not path.is_file():
        raise SourceError("file_missing", f"{path.name} does not exist")
    return path


async def read_cues(ref: TrackRef, probe: ProbeResult, work_dir: Path) -> list[SourceCue]:
    """Text cues for an embedded or sidecar text track."""
    if ref.origin == "embedded":
        track = next((t for t in probe.tracks if t.index == ref.stream_index), None)
        if track is None or not track.is_text:
            raise SourceError("unreadable", f"stream {ref.stream_index} is not a text track")
        path = await extract_text_track(Path(probe.video_path), track.index, work_dir)
    else:
        path = await asyncio.to_thread(ref_path, ref, probe, work_dir)
    return await asyncio.to_thread(read_subtitle_file, path)

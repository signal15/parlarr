"""OCR of image subtitles (PGS, VobSub) with ffmpeg and the tesseract CLI (spec lesson 2).

ffmpeg renders every subtitle event as a grey PNG named after its timestamp in milliseconds
(``sub2video``); each picture is cropped to its ink, inverted to black on white, written as
PGM and read by ``tesseract``. Off by default: ``sources.priority`` disables ``ocr``.
"""

import asyncio
import os
import shutil
import struct
import tempfile
import zlib
from itertools import islice, pairwise
from pathlib import Path
from statistics import median

from parlarr.core import ffmpeg
from parlarr.core.models import SourceCue
from parlarr.core.scripts import Script
from parlarr.settings.sections.sources import OcrConfig
from parlarr.sources.langid import require_language
from parlarr.sources.models import (
    CheckpointFn,
    ProbeResult,
    ProgressFn,
    SourceError,
    TrackRef,
)
from parlarr.sources.probe import ffmpeg_error
from parlarr.sources.read import MAX_CUES, ref_path

TESSERACT = "tesseract"
MAX_CUE_MS = 10_000  # an image left on screen without a clearing event ends after this
# Rendered pictures (events plus their clearing pictures) beyond which a track is refused, so a
# hostile image track cannot keep a worker busy for hours (SEC-37).
MAX_PICTURES = 2 * MAX_CUES
# Scripts written without spaces between words: tesseract's word boxes are joined directly.
_UNSPACED = frozenset(
    {Script.HAN, Script.HIRAGANA, Script.KATAKANA, Script.THAI, Script.LAO, Script.KHMER}
    | {Script.MYANMAR}
)
_MARGIN = 10
_LINE_PX = 15
_NEGATE = bytes(255 - i for i in range(256))


async def tesseract_languages() -> set[str] | None:
    """Installed traineddata names; None when tesseract is missing."""
    try:
        result = await ffmpeg.run([TESSERACT, "--list-langs"], timeout=30)
    except ffmpeg.FfmpegError:
        return None
    text = (result.stdout or result.stderr).decode(errors="replace")
    return {line.strip() for line in text.splitlines() if line.strip() and "List of" not in line}


def traineddata(language: str, config: OcrConfig) -> str:
    """The tesseract language data for ``language``: the override, else ISO 639-2/T."""
    code = require_language(language).code
    if override := config.tesseract_languages.get(code) or config.tesseract_languages.get(language):
        return override
    lang = require_language(code)
    return "chi_sim" if code == "zh" else lang.iso639_2t or lang.iso639_3


def _make_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _source(ref: TrackRef, probe: ProbeResult, work_dir: Path) -> tuple[Path, int, bool]:
    """(file, stream index, whether the file holds other streams) of an image track."""
    if ref.origin == "embedded":
        track = next((t for t in probe.tracks if t.index == ref.stream_index), None)
        if track is None or not track.is_image:
            raise SourceError("unreadable", f"stream {ref.stream_index} is not an image track")
        return Path(probe.video_path), track.index, True
    path = ref_path(ref, probe, work_dir)
    if path.suffix.casefold() == ".sub":
        path = next(
            (p for p in (path.with_suffix(".idx"), path.with_suffix(".IDX")) if p.is_file()), path
        )
    if path.suffix.casefold() not in (".sup", ".idx"):
        raise SourceError("unreadable", f"{path.name} is not a PGS or VobSub file")
    return path, 0, False


def _gray_png(path: Path) -> tuple[int, int, bytes]:
    """(width, height, pixels) of an 8-bit grey PNG written with ffmpeg's ``-pred none``."""
    data = path.read_bytes()
    pos, idat, width, height = 8, bytearray(), 0, 0
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if (depth, colour, interlace) != (8, 0, 0):
                raise SourceError("ocr_failed", f"unexpected PNG layout in {path.name}")
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw = zlib.decompress(idat)
    stride = width + 1
    if any(raw[y * stride] for y in range(height)):
        raise SourceError("ocr_failed", f"unexpected PNG row filter in {path.name}")
    return width, height, b"".join(raw[y * stride + 1 : (y + 1) * stride] for y in range(height))


def _crop_pgm(width: int, height: int, pixels: bytes) -> bytes | None:
    """Black-on-white binary PGM of the ink's bounding box with a white margin; None if blank.

    Large text is shrunk with a box filter until its tallest line is under ``2 * _LINE_PX``
    pixels: tesseract reads big and blocky glyphs far better once they are smoothed down.
    """
    ink = [y for y in range(height) if pixels[y * width : (y + 1) * width].strip(b"\0")]
    if not ink:
        return None
    rows = [pixels[y * width : (y + 1) * width] for y in ink]
    left = min(len(row) - len(row.lstrip(b"\0")) for row in rows)
    right = max(len(row.rstrip(b"\0")) for row in rows)
    tallest = run = 1
    for above, below in pairwise(ink):
        run = run + 1 if below == above + 1 else 1
        tallest = max(tallest, run)
    f = max(1, tallest // _LINE_PX)
    w, h = -(-(right - left) // f), -(-(ink[-1] + 1 - ink[0]) // f)
    box = [
        pixels[y * width + left : y * width + right].ljust(w * f, b"\0")
        if y < height
        else bytes(w * f)
        for y in range(ink[0], ink[0] + h * f)
    ]
    if f > 1:
        box = [
            bytes(
                sum(row[x * f + i] for row in box[y * f : (y + 1) * f] for i in range(f)) // (f * f)
                for x in range(w)
            )
            for y in range(h)
        ]
    blank = bytes(w + 2 * _MARGIN)
    side = bytes(_MARGIN)
    image = [blank] * _MARGIN + [side + row + side for row in box] + [blank] * _MARGIN
    return b"P5\n%d %d\n255\n" % (w + 2 * _MARGIN, h + 2 * _MARGIN) + b"".join(image).translate(
        _NEGATE
    )


def _pictures(frames: Path) -> list[Path]:
    """The rendered pictures in time order (their names are zero-padded milliseconds)."""
    pictures = sorted(frames.glob("*.png"))
    if len(pictures) > MAX_PICTURES:
        raise SourceError("ocr_failed", f"more than {MAX_PICTURES} subtitle pictures")
    return pictures


def _shot(picture: Path) -> tuple[int, bytes | None]:
    return int(picture.stem), _crop_pgm(*_gray_png(picture))


def _events(shots: list[tuple[int, bytes | None]]) -> list[tuple[int, int, bytes]]:
    """(start_ms, end_ms, PGM) for every picture that differs from the one before it; it ends
    when the next different picture (usually a blank one) appears."""
    events = []
    for i, (start, pgm) in enumerate(shots):
        if pgm is None or (i and shots[i - 1][1] == pgm):
            continue
        end = next((s for s, p in islice(shots, i + 1, None) if p != pgm), start + MAX_CUE_MS)
        events.append((start, min(end, start + MAX_CUE_MS), pgm))
    return events


def _tsv_text(tsv: str, min_confidence: int, language: str) -> str:
    """The text of tesseract's TSV output, one line per text line (words joined by spaces, or
    directly for a language written without them), or "" when the median word confidence is
    below ``min_confidence``. Noise (a logo, a smudge) scores low throughout, while
    one hard word keeps its line: the translation step fixes obvious source typos (lesson 4)."""
    lines: dict[tuple[str, str, str], list[str]] = {}
    confidences = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) == 12 and cols[0] == "5" and cols[11].strip():
            lines.setdefault((cols[2], cols[3], cols[4]), []).append(cols[11].strip())
            confidences.append(float(cols[10]))
    if not confidences or median(confidences) < min_confidence:
        return ""
    joiner = "" if require_language(language).script in _UNSPACED else " "
    return "\n".join(joiner.join(words) for words in lines.values())


async def ocr_track(
    ref: TrackRef,
    probe: ProbeResult,
    language: str,
    work_dir: Path,
    config: OcrConfig,
    *,
    progress: ProgressFn | None = None,
    checkpoint: CheckpointFn | None = None,
) -> list[SourceCue]:
    """Render PGS/VobSub bitmaps with ffmpeg, OCR each with the tesseract CLI, return timed cues."""
    work_dir = await asyncio.to_thread(_make_dir, work_dir)
    source, stream, muxed = await asyncio.to_thread(_source, ref, probe, work_dir)
    folder = source.parent
    data = traineddata(language, config)
    installed = await tesseract_languages()
    if installed is None:
        raise SourceError("ocr_failed", "tesseract is not installed")
    if data not in installed:
        raise SourceError("ocr_failed", f"tesseract has no {data} language data")
    base = [ffmpeg.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    # work_dir is absolute, so no file argument can start with '-' and be read as an option.
    work = Path(await asyncio.to_thread(tempfile.mkdtemp, dir=work_dir, prefix="ocr-"))
    try:
        try:
            if muxed:
                # Copy the stream out first: rendering from the full file would also emit a
                # blank "heartbeat" picture for every audio and video packet between cues.
                # -copyts keeps the cue times (see extract.py).
                copy = work / "track.mkv"
                args = [
                    "-copyts",
                    "-i",
                    "file:" + os.fspath(source),
                    "-map",
                    f"0:{stream}",
                    "-c",
                    "copy",
                ]
                await ffmpeg.run([*base, *args, "-f", "matroska", str(copy)], timeout=1800)
                source, stream = copy, 0
            frames = work / "frames"
            frames.mkdir()
            graph = f"[0:{stream}]premultiply=inplace=1,format=gray,settb=1/1000[ocr]"
            await ffmpeg.run(
                [
                    *base,
                    *("-copyts", "-i", "file:" + os.fspath(source), "-filter_complex", graph),
                    *("-map", "[ocr]", "-fps_mode", "passthrough", "-frame_pts", "1"),
                    *("-c:v", "png", "-pred", "none", str(frames / "%012d.png")),
                ],
                timeout=1800,
            )
        except ffmpeg.FfmpegError as exc:
            raise ffmpeg_error(
                exc, "cannot render image subtitles", hide=[folder, work_dir]
            ) from exc
        shots = []
        for picture in await asyncio.to_thread(_pictures, frames):
            if checkpoint:
                await checkpoint()
            shots.append(await asyncio.to_thread(_shot, picture))
        events = _events(shots)
        cues: list[tuple[int, int, str]] = []
        for i, (start, end, pgm) in enumerate(events):
            if checkpoint:
                await checkpoint()
            image = work / "cue.pgm"
            await asyncio.to_thread(image.write_bytes, pgm)
            args = [TESSERACT, str(image), "stdout", "-l", data, "--psm", str(config.psm), "tsv"]
            try:
                result = await ffmpeg.run(args, timeout=60)
            except ffmpeg.FfmpegError as exc:
                raise ffmpeg_error(
                    exc, "tesseract failed", code="ocr_failed", hide=[work_dir]
                ) from exc
            tsv = result.stdout.decode(errors="replace")
            if text := _tsv_text(tsv, config.min_confidence, language):
                cues.append((start, end, text))
            if progress:
                progress((i + 1) / len(events), f"OCR {i + 1}/{len(events)}")
    finally:
        await asyncio.to_thread(shutil.rmtree, work, ignore_errors=True)
    return [SourceCue(index=i, start_ms=a, end_ms=b, text=t) for i, (a, b, t) in enumerate(cues)]

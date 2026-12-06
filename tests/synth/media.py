"""Synthetic media generator (docs/design/04-testing.md section 6).

Builds a 60 s Matroska test pattern with tone audio, text subtitle tracks (full, forced,
English reference, bilingual Chinese + target language), a PGS track muxed from a generated
``.sup`` and its VobSub transcode, plus sidecar files. Every word comes from the invented
corpus; nothing generated is committed (brief D18).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from parlarr.core.languages import get_language
from tests.synth import vobsub
from tests.synth.pgs import write_sup
from tests.synth.timeline import CUE_COUNT, DURATION_MS, FORCED, cue_span, script

BASE = "Parlarr Test Pattern (2024)"
OCR_TEXTS = ("BONJOUR MARGAUX", "ON Y VA", "IL FAIT FROID")
VARIANTS = ("full", "audio_only", "sidecar_only", "image_only", "untagged")
Cues = Sequence[tuple[int, int, str]]

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, \
Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, \
Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,16,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,\
2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


@dataclass(frozen=True)
class SynthMedia:
    video: Path  # absolute path of the .mkv
    sidecars: dict[str, Path]  # "fr.srt", "fr.forced.srt", "en.sdh.srt", ... -> path
    streams: dict[str, int]  # "video", "audio", "fr", "fr_forced", "en", ... -> ffprobe index
    cue_counts: dict[str, int]  # "fr": 28, "fr_forced": 6, "en": 28, "zh_fr": 28, "pgs": 3, ...
    ocr_texts: tuple[str, ...]  # ("BONJOUR MARGAUX", "ON Y VA", "IL FAIT FROID")
    duration_ms: int  # 60_000


def _clock(ms: int, sep: str) -> str:
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def write_srt(path: Path, cues: Cues) -> None:
    blocks = [
        f"{i}\n{_clock(a, ',')} --> {_clock(b, ',')}\n{text}\n"
        for i, (a, b, text) in enumerate(cues, 1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")


def write_vtt(path: Path, cues: Cues) -> None:
    blocks = [f"{_clock(a, '.')} --> {_clock(b, '.')}\n{text}\n" for a, b, text in cues]
    path.write_text("WEBVTT\n\n" + "\n".join(blocks), encoding="utf-8")


def _ass_time(ms: int) -> str:
    cs = ms // 10
    return f"{cs // 360_000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_ass(path: Path, cues: Cues) -> None:
    events = "".join(
        f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Default,,0,0,0,,{text}\n" for a, b, text in cues
    )
    path.write_text(ASS_HEADER + events, encoding="utf-8")


def _sdh(cues: Cues) -> list[tuple[int, int, str]]:
    """English with SDH: every 4th cue gets a speaker label, every 7th is a sound, cue 9 music."""
    out = []
    for k, (a, b, text) in enumerate(cues):
        if k == 9:
            text = "♪ invented humming ♪"
        elif k % 7 == 6:
            text = "[door slams]"
        elif k % 4 == 0:
            text = f"{('MARGAUX', 'YANIS')[k // 4 % 2]}: {text}"
        out.append((a, b, text))
    return out


def _ffmpeg(args: list[str], cwd: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        timeout=120,
    )


def build_media(
    out_dir: Path, *, variant: str = "full", language: str = "fr", audio: str = "tone"
) -> SynthMedia:
    """Generate the synthetic file and its sidecars in ``out_dir`` (see the module docstring)."""
    if variant not in VARIANTS or audio not in ("tone", "silent"):
        raise ValueError(f"unknown variant {variant!r} or audio {audio!r}")
    lang = get_language(language)
    if lang is None or lang.iso639_2b is None:
        raise ValueError(f"unknown language {language!r}")
    code, tag, title = (
        lang.code,
        lang.iso639_2b,
        lang.native_name[:1].upper() + lang.native_name[1:],
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = script(code)
    full = [(a, b, line["text"]) for a, b, line in lines]
    forced = [cue for k, cue in enumerate(full) if k in FORCED]
    english = [(a, b, line["natural"]) for a, b, line in lines]
    zh = script("zh")
    bilingual = [
        (a, b, f"{z[2]['text']}\\N{line['text']}")
        for (a, b, line), z in zip(lines, zh, strict=True)
    ]
    images = [(*cue_span(k), text) for k, text in enumerate(OCR_TEXTS)]

    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        work = Path(tmp)
        write_srt(work / "full.srt", full)
        write_srt(work / "forced.srt", forced)
        write_srt(work / "en.srt", english)
        write_ass(work / "bilingual.ass", bilingual)
        write_sup(work / "img.sup", images)

        # Per subtitle stream: input args (none = reuse the previous input), metadata
        # ("key=value") and dispositions ("+forced"), stream key, cue count.
        tracks: list[tuple[list[str], list[str], str, int]] = []
        if variant in ("full", "untagged"):
            full_tags = (
                [f"title={title}"]
                if variant == "untagged"
                else [f"language={tag}", f"title={title}"]
            )
            tracks += [
                (["-i", "full.srt"], full_tags, code, CUE_COUNT),
                (
                    ["-i", "forced.srt"],
                    [f"language={tag}", "title=Forced", "+forced"],
                    f"{code}_forced",
                    len(FORCED),
                ),
                (["-i", "en.srt"], ["language=eng", "title=English", "+default"], "en", CUE_COUNT),
                (
                    ["-i", "bilingual.ass"],
                    ["language=chi", f"title=Simplified Chinese & {lang.name}"],
                    f"zh_{code}",
                    CUE_COUNT,
                ),
            ]
        if variant in ("full", "untagged", "image_only"):
            tracks.append(
                (
                    ["-fix_sub_duration", "-i", "img.sup"],
                    [f"language={tag}", "title=PGS", "+0"],
                    "pgs",
                    3,
                )
            )
        if variant in ("full", "untagged"):
            tracks.append(([], [f"language={tag}", "title=VobSub", "+0"], "vobsub", 3))

        source = (
            "sine=frequency=440:sample_rate=16000"
            if audio == "tone"
            else "anullsrc=channel_layout=mono:sample_rate=16000"
        )
        args = [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=320x180:rate=10:duration={DURATION_MS // 1000}",
        ]
        args += ["-f", "lavfi", "-i", f"{source}:duration={DURATION_MS // 1000}"]
        maps = ["-map", "0:v", "-map", "1:a"]
        meta = ["-metadata:s:a:0", f"language={tag}"]
        streams = {"video": 0, "audio": 1}
        counts: dict[str, int] = {}
        next_input = 2
        for s, (inputs, tags, key, count) in enumerate(tracks):
            if inputs:
                args += inputs
                maps += ["-map", str(next_input)]
                next_input += 1
            else:  # VobSub: a second copy of the PGS input, transcoded below
                maps += ["-map", str(next_input - 1)]
            for item in tags:
                if item.startswith("+"):
                    meta += [f"-disposition:s:{s}", item[1:]]
                else:
                    meta += [f"-metadata:s:s:{s}", item]
            streams[key] = 2 + s
            counts[key] = count
        codecs = [
            "-copyts",
            "-c:v",
            "mpeg4",
            "-q:v",
            "10",
            "-c:a",
            "aac",
            "-b:a",
            "32k",
            "-c:s",
            "copy",
        ]
        if "vobsub" in streams:
            codecs += [f"-c:s:{streams['vobsub'] - 2}", "dvdsub"]
        video = out_dir / f"{BASE}.mkv"
        _ffmpeg([*args, *maps, *codecs, *meta, str(video)], work)

        sidecars: dict[str, Path] = {}

        def sidecar(suffix: str) -> Path:
            sidecars[suffix] = out_dir / f"{BASE}.{suffix}"
            return sidecars[suffix]

        if variant == "sidecar_only":
            write_srt(sidecar(f"{code}.srt"), full)
        elif variant in ("full", "untagged"):
            decoy = "es" if code != "es" else "pt"
            write_srt(sidecar(f"{code}.srt"), full)
            write_srt(sidecar(f"{code}.forced.srt"), forced)
            write_srt(sidecar("en.sdh.srt"), _sdh(english))
            write_srt(sidecar(f"{decoy}.srt"), english)
            write_vtt(sidecar("de.vtt"), [(a, b, line["text"]) for a, b, line in script("de")])
            write_ass(sidecar("ja.ass"), [(a, b, line["text"]) for a, b, line in script("ja")])
            shutil.copyfile(work / "img.sup", sidecar(f"{code}.sup"))
            vobsub.write_pair(
                video, streams["vobsub"], sidecar(f"{code}.idx"), sidecar(f"{code}.sub"), code
            )
    return SynthMedia(video, sidecars, streams, counts, OCR_TEXTS, DURATION_MS)

#!/usr/bin/env python3
"""Render the README example frames (PR-28, spec section 13; issue #106) with the
real renderer.

Writes ``docs/examples/example-<name>.ass`` for the inline and column layouts of one invented
French cue, and for the column layout of one invented Arabic cue with its transliteration line
(``example-column-ar``; brief D18: no film-derived text), then burns each script into a neutral
1920x1080 frame with ffmpeg and libass, exactly like the style preview, and keeps the part
that holds the text as ``docs/examples/example-<name>.png``.

Fonts come from ``tests/fixtures/fonts`` (Noto Sans subsets, OFL), so the column layout and the
frames do not depend on the fonts of the machine. The frames need ffmpeg with libass: the Docker
image's or Debian's ffmpeg (Homebrew's lacks libass). The scripts need no ffmpeg.

Usage: uv run python scripts/render_examples.py [--check] [--ass-only]
--check compares the committed .ass files with what the renderer produces now (CI); a change
means the renderer's output changed: run the script and commit the new scripts and frames.
"""

import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

from parlarr.core import ffmpeg
from parlarr.core.languages import Language, get_language
from parlarr.core.models import Cue, LitPair
from parlarr.renderer.column import render_column
from parlarr.renderer.fonts import FontResolver
from parlarr.renderer.inline import render_inline
from parlarr.renderer.preview import render_preview
from parlarr.settings.sections.output_style import OutputStyleSettings

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "examples"
FONTS = ROOT / "tests" / "fixtures" / "fonts"
# The part of the 1920x1080 frame kept: the three lines (about 1090 x 140 px, centred, near the
# bottom) with a margin of about 30 to 60 px. Cropping to the text keeps the gloss line legible
# when a README or a phone shrinks the image to the page width.
STRIP_WIDTH, STRIP_HEIGHT = 1200, 200
STRIP_X, STRIP_Y = (1920 - STRIP_WIDTH) // 2, 860
# A cue with a transliteration line has four lines, so its strip starts higher.
STRIP_HEIGHT_4, STRIP_Y_4 = 240, 820

# Invented dialogue. "C'est" glosses to two words (one-to-many); every gloss word points to the
# source token it translates, so it takes that token's colour.
TOKENS = ["C'est", "pas", "grave,", "on", "prendra", "le", "prochain", "train."]
GLOSS = [
    ("it", 0),
    ("is", 0),
    ("not", 1),
    ("serious", 2),
    ("we", 3),
    ("will-take", 4),
    ("the", 5),
    ("next", 6),
    ("train", 7),
]
CUE = Cue(
    index=0,
    start_ms=0,
    end_ms=5_000,
    source=" ".join(TOKENS),
    tokens=TOKENS,
    lit=[LitPair(gloss=gloss, token=token) for gloss, token in GLOSS],
    natural="No big deal, we'll catch the next train.",
)

# Invented Arabic dialogue for the website: it reads right to left, and the column layout places
# the words right to left itself; the practical transliteration (what parlarr.transliterate
# writes for the vocalised line) and the English gloss stay left to right under their words.
AR_TOKENS = ["الجو", "جميل", "اليوم،", "هيا", "نخرج."]
AR_CUE = Cue(
    index=0,
    start_ms=0,
    end_ms=5_000,
    source=" ".join(AR_TOKENS),
    tokens=AR_TOKENS,
    translit=["al-jaww", "jamil", "al-yawm,", "hayya", "nakhruj."],
    lit=[
        LitPair(gloss=gloss, token=token)
        for token, gloss in enumerate(["the-weather", "beautiful", "today", "come-on", "we-go-out"])
    ],
    natural="It's a lovely day, let's go out.",
)


def _language(code: str) -> Language:
    language = get_language(code)
    if language is None:
        raise SystemExit(f"{code} is missing from core.languages")
    return language


def scripts() -> dict[str, str]:
    """The .ass text per example name, with the default output style."""
    french, arabic = _language("fr"), _language("ar")
    style = OutputStyleSettings()
    fonts = FontResolver([FONTS], {})
    title = "Parlarr example (invented dialogue)"
    return {
        "inline": render_inline([CUE], style, language=french, fonts=fonts, title=title),
        "column": render_column([CUE], style, language=french, fonts=fonts, title=title),
        "column-ar": render_column([AR_CUE], style, language=arabic, fonts=fonts, title=title),
    }


async def frame(ass_text: str, out_png: Path, *, four_lines: bool = False) -> None:
    height, top = (STRIP_HEIGHT_4, STRIP_Y_4) if four_lines else (STRIP_HEIGHT, STRIP_Y)
    with tempfile.TemporaryDirectory(prefix="parlarr-example-") as tmp:
        full = Path(tmp) / "full.png"
        await render_preview(ass_text, out_png=full, fonts_dir=FONTS)
        crop = f"crop={STRIP_WIDTH}:{height}:{STRIP_X}:{top}"
        args = [ffmpeg.FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(full)]
        await ffmpeg.run([*args, "-vf", crop, "-y", str(out_png)], timeout=30)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if a committed .ass differs")
    parser.add_argument("--ass-only", action="store_true", help="write the scripts, no frames")
    parser.add_argument("--out", type=Path, default=OUT, help="output folder")
    args = parser.parse_args(argv)
    texts = scripts()
    if args.check:
        stale = [
            f"example-{layout}.ass"
            for layout, text in texts.items()
            if not (args.out / f"example-{layout}.ass").is_file()
            or (args.out / f"example-{layout}.ass").read_text(encoding="utf-8-sig") != text
        ]
        if stale:
            print(f"out of date: {', '.join(stale)}; run {Path(__file__).name}", file=sys.stderr)
            return 1
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    for layout, text in texts.items():
        (args.out / f"example-{layout}.ass").write_text(text, encoding="utf-8-sig")
        if not args.ass_only:
            asyncio.run(
                frame(text, args.out / f"example-{layout}.png", four_lines=layout == "column-ar")
            )
        print(f"wrote example-{layout}" + (".ass" if args.ass_only else ".ass and .png"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

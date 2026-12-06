#!/usr/bin/env python3
"""Subset the landing page's script fonts to exactly the characters the page uses (issue #106).

The page is set in Noto Sans: ``website/fonts/noto-sans.woff2`` and its italic are Latin subsets
that cover ``BASE``. The language examples need more, each in a face of its own: Cyrillic and
Latin letters with tone marks or macrons (``noto-sans-ext.woff2``, more Noto Sans), Japanese
(``noto-sans-jp.woff2``), simplified Chinese (``noto-sans-sc.woff2``) and Arabic
(``noto-sans-arabic.woff2``). This script collects those characters from ``website/index.html``,
writes each subset and sets the matching ``unicode-range`` in ``website/css/site.css``, so a
browser fetches a face only when the page shows one of its characters. Run it after changing an
example line; tests/scripts/test_site.py fails while the page and the ranges disagree.

The source fonts (SIL Open Font License 1.1) come from the google/fonts repository on GitHub
(``ofl/notosans``, ``ofl/notosansjp``, ``ofl/notosanssc``, ``ofl/notosansarabic``). The Japanese,
Chinese and Arabic faces are cut at weight 700, the only one the examples set them in; the extra
Noto Sans keeps both axes, like the main face it extends.

Usage: uv run --with brotli python scripts/subset_site_fonts.py <folder with the source fonts>
"""

import re
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "website" / "index.html"
CSS = ROOT / "website" / "css" / "site.css"
FONTS = ROOT / "website" / "fonts"
# What noto-sans.woff2 and noto-sans-italic.woff2 cover (docs/maintainers/docs-site.md).
BASE = frozenset(
    chr(c)
    for lo, hi in ((0x20, 0x7E), (0xA0, 0xFF), (0x152, 0x153), (0x2013, 0x2014), (0x2018, 0x201D))
    for c in range(lo, hi + 1)
) | {"•", "…"}
# file in website/fonts -> (source font, axis values to pin; empty keeps the font variable)
FACES = {
    "noto-sans-ext.woff2": ("NotoSans[wdth,wght].ttf", {}),
    "noto-sans-jp.woff2": ("NotoSansJP[wght].ttf", {"wght": 700}),
    "noto-sans-sc.woff2": ("NotoSansSC[wght].ttf", {"wght": 700}),
    "noto-sans-arabic.woff2": ("NotoSansArabic[wdth,wght].ttf", {"wdth": 100, "wght": 700}),
}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}


class Text(HTMLParser):
    """The page's text by the language it is marked as (inherited ``lang``), with ``dir``."""

    def __init__(self) -> None:
        super().__init__()
        self.stack = [("en", "ltr")]
        self.runs: list[tuple[str, str, str]] = []  # (lang, dir, text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in VOID:
            a, (lang, direction) = dict(attrs), self.stack[-1]
            self.stack.append((a.get("lang") or lang, a.get("dir") or direction))

    def handle_endtag(self, tag: str) -> None:
        if tag not in VOID:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        self.runs.append((*self.stack[-1], data))


def text(page: Path = PAGE) -> list[tuple[str, str, str]]:
    parser = Text()
    parser.feed(page.read_text(encoding="utf-8"))
    return parser.runs


def needed(page: Path = PAGE) -> dict[str, set[str]]:
    """The characters each face must cover."""
    runs = text(page)
    every = {c for _, _, t in runs for c in t}

    def cjk(lang: str) -> set[str]:
        return {
            c for code, _, t in runs if code.split("-") == [lang] for c in t if ord(c) >= 0x2E80
        }

    def named(*prefixes: str) -> set[str]:
        return {c for c in every - BASE if unicodedata.name(c, "").startswith(prefixes)}

    return {
        "noto-sans-ext.woff2": named("LATIN", "CYRILLIC", "GREEK"),
        "noto-sans-jp.woff2": cjk("ja"),
        "noto-sans-sc.woff2": cjk("zh"),
        "noto-sans-arabic.woff2": named("ARABIC"),
    }


def unicode_range(chars: set[str]) -> str:
    """``U+0410, U+0430-0432``: the code points, consecutive ones as a range."""
    runs: list[list[int]] = []
    for code in sorted(ord(c) for c in chars):
        if runs and code == runs[-1][1] + 1:
            runs[-1][1] = code
        else:
            runs.append([code, code])
    return ", ".join(f"U+{a:04X}" + (f"-{b:04X}" if b > a else "") for a, b in runs)


def css_ranges(css: str) -> dict[str, set[str]]:
    """The characters of each ``@font-face`` in the stylesheet that has a ``unicode-range``."""
    faces = {}
    for block in re.findall(r"@font-face \{([^}]*)\}", css):
        url = re.search(r'url\("\.\./fonts/([^"]+)"\)', block)
        found = re.search(r"unicode-range: ([^;]+);", block)
        if url and found:
            chars = set()
            for part in found[1].split(","):
                lo, _, hi = part.strip().removeprefix("U+").partition("-")
                chars |= {chr(c) for c in range(int(lo, 16), int(hi or lo, 16) + 1)}
            faces[url[1]] = chars
    return faces


def set_range(css: str, name: str, chars: set[str]) -> str:
    """``css`` with the ``unicode-range`` of the face loaded from ``name`` set to ``chars``."""
    face = re.escape(f'url("../fonts/{name}")')
    value = unicode_range(chars)
    css, found = re.subn(
        r"(@font-face \{[^}]*" + face + r"[^}]*unicode-range: )[^;]+", lambda m: m[1] + value, css
    )
    if found != 1:
        raise SystemExit(f"site.css: no @font-face with a unicode-range for {name}")
    return css


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    from fontTools import subset  # type: ignore[import-untyped]  # fontTools has no type hints
    from fontTools.ttLib import TTFont  # type: ignore[import-untyped]
    from fontTools.varLib import instancer  # type: ignore[import-untyped]

    src, css = Path(args[0]), CSS.read_text(encoding="utf-8")
    for name, chars in needed().items():
        source, pin = FACES[name]
        font = TTFont(src / source, recalcTimestamp=False)
        if pin:
            font = instancer.instantiateVariableFont(font, pin)
        options = subset.Options(flavor="woff2", layout_features=["*"], name_IDs=["*"])
        options.hinting = False
        subsetter = subset.Subsetter(options)
        subsetter.populate(text="".join(chars))
        subsetter.subset(font)
        font.flavor = "woff2"
        font.save(FONTS / name)
        css = set_range(css, name, chars)
        print(f"{name}: {len(chars)} characters, {(FONTS / name).stat().st_size} bytes")
    CSS.write_text(css, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

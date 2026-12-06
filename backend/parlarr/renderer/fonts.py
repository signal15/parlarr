"""Fonts for the renderers: which family a text uses, where its file is, how wide the text
is in that exact font, and the ASS ``[Fonts]`` section that embeds subsets of the used fonts.

Widths follow libass: a font at size N is scaled so that its OS/2 Windows ascent plus descent
(hhea ascent minus descent when those are zero) is N pixels, the VSFilter convention, so a line
of text is exactly N pixels tall.
"""

import io
import logging
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache, cached_property
from pathlib import Path

from fontTools import subset  # type: ignore[import-untyped]  # fontTools ships no type hints
from fontTools.ttLib import TTCollection, TTFont  # type: ignore[import-untyped]  # fontTools ships no type hints

from parlarr.core.languages import Language
from parlarr.core.models import CamelModel
from parlarr.core.scripts import Script

log = logging.getLogger(__name__)

DEFAULT_FAMILY = "Noto Sans"  # Latin, Cyrillic and Greek, and the fallback for missing glyphs
SYSTEM_FONT_DIR = Path("/usr/share/fonts")  # Debian's Noto packages in the Docker image

# Families the Docker image ships (fonts-noto-core, fonts-noto-cjk), keyed by Script value or by
# language code. A language key applies to text in that language's own script only.
DEFAULT_FONTS: dict[str, str] = {
    "default": DEFAULT_FAMILY,
    Script.ARABIC: "Noto Naskh Arabic",
    Script.HAN: "Noto Sans CJK SC",
    Script.HIRAGANA: "Noto Sans CJK JP",
    Script.KATAKANA: "Noto Sans CJK JP",
    Script.HANGUL: "Noto Sans CJK KR",
    **{
        script: f"Noto Sans {script.value}"
        for script in (
            Script.HEBREW,
            Script.THAI,
            Script.LAO,
            Script.KHMER,
            Script.MYANMAR,
            Script.DEVANAGARI,
            Script.BENGALI,
            Script.GURMUKHI,
            Script.GUJARATI,
            Script.ORIYA,
            Script.TAMIL,
            Script.TELUGU,
            Script.KANNADA,
            Script.MALAYALAM,
            Script.SINHALA,
            Script.GEORGIAN,
            Script.ARMENIAN,
            Script.ETHIOPIC,
        )
    },
    "ja": "Noto Sans CJK JP",
    "ko": "Noto Sans CJK KR",
    "yue": "Noto Sans CJK TC",
}

# Japanese mixes Han and kana, Korean Hangul and Han: one CJK family covers the whole cue.
_CJK = frozenset({Script.HAN, Script.HIRAGANA, Script.KATAKANA, Script.HANGUL})

# One letter per script, to report which scripts a font covers.
_SAMPLES = {
    Script.LATIN: "a",
    Script.CYRILLIC: "д",
    Script.GREEK: "λ",
    Script.ARABIC: "ب",
    Script.HEBREW: "א",
    Script.HAN: "中",
    Script.HIRAGANA: "あ",
    Script.KATAKANA: "ア",
    Script.HANGUL: "한",
    Script.THAI: "ก",
    Script.LAO: "ກ",
    Script.KHMER: "ក",
    Script.MYANMAR: "က",
    Script.DEVANAGARI: "क",
    Script.BENGALI: "ক",
    Script.GURMUKHI: "ਕ",
    Script.GUJARATI: "ક",
    Script.ORIYA: "କ",
    Script.TAMIL: "க",
    Script.TELUGU: "క",
    Script.KANNADA: "ಕ",
    Script.MALAYALAM: "ക",
    Script.SINHALA: "ක",
    Script.GEORGIAN: "ა",
    Script.ARMENIAN: "ժ",
    Script.ETHIOPIC: "አ",
}

# Combining marks and format characters take no horizontal space once shaped (HarfBuzz zeroes
# mark advances and hides default-ignorable characters such as U+2060 WORD JOINER).
ZERO_WIDTH = frozenset({"Mn", "Me", "Cf"})
_FONT_SUFFIXES = frozenset({".ttf", ".otf", ".ttc", ".otc"})
# Name records kept in embedded subsets: names, version and the OFL licence (IDs 13 and 14).
_EMBED_NAME_IDS = [0, 1, 2, 3, 4, 5, 6, 13, 14]


def font_dirs(config_dir: Path) -> list[Path]:
    """Where the app looks for fonts: the user's ``<config>/fonts`` first, then the system's."""
    return [config_dir / "fonts", SYSTEM_FONT_DIR]


class FontInfo(CamelModel):
    family: str
    scripts: list[str]
    file: str | None  # basename of the resolved font file
    available: bool


@dataclass(frozen=True)
class _Face:
    family: str
    path: Path
    number: int  # font index inside a collection (.ttc), 0 otherwise
    bold: bool
    italic: bool


@dataclass(frozen=True)
class _Metrics:
    cmap: dict[int, str]
    advances: dict[str, int]
    units: float  # font units per pixel of font size
    notdef: int


class FontResolver:
    """Find font files by family in ``font_dirs`` (earlier directories win) and measure text.

    ``overrides`` maps language codes or Script values to family names (setting
    ``output_style.fonts``).
    """

    def __init__(self, font_dirs: Sequence[Path], overrides: Mapping[str, str]) -> None:
        self.font_dirs = list(font_dirs)
        self.overrides = dict(overrides)
        self._metrics: dict[_Face, _Metrics] = {}

    def family_for(
        self, language: Language, script: Script, *, default: str = DEFAULT_FAMILY
    ) -> str:
        """Family for text of ``script`` in a cue of ``language``.

        Precedence: override(language) > override(script) > DEFAULT_FONTS (language, script)
        > ``default``. Language keys apply only to the language's own script (all CJK scripts
        count as one), so a Latin name inside a Hebrew cue keeps the Latin font. The inline
        renderer passes its style font as ``default`` for Latin, Cyrillic and Greek text.
        """
        own = script == language.script or {script, language.script} <= _CJK
        keys = ([language.code] if own else []) + [script.value]
        for table in (self.overrides, DEFAULT_FONTS):
            for key in keys:
                if key in table:
                    return table[key]
        return default

    def font_file(self, family: str, *, bold: bool = False, italic: bool = False) -> Path | None:
        face = self._face(family, bold, italic)
        return face.path if face else None

    def measure(
        self, text: str, family: str, size: float, *, bold: bool = False, italic: bool = False
    ) -> float:
        """Advance width of ``text`` in pixels at font size ``size`` (PlayRes units).

        A family that is not installed is measured with ``DEFAULT_FAMILY``; characters the font
        lacks are measured with ``DEFAULT_FAMILY`` like a player's font fallback would draw them.
        Raises LookupError when not even ``DEFAULT_FAMILY`` is installed.
        """
        # ponytail: nominal glyph advances, no GSUB shaping or GPOS kerning; Arabic joining forms
        # are usually narrower than the isolated forms measured here, so RTL columns come out a
        # little wide. Upgrade to HarfBuzz shaping (uharfbuzz) if the slack becomes visible.
        fallback = self._load(DEFAULT_FAMILY, bold, italic)
        primary = self._load(family, bold, italic) or fallback
        if primary is None:
            folders = ", ".join(map(str, self.font_dirs))
            raise LookupError(f"font {DEFAULT_FAMILY!r} is not installed in {folders}")
        total = 0.0
        for char in text:
            if unicodedata.category(char) in ZERO_WIDTH:
                continue
            for metrics in (primary, fallback):
                if metrics and ord(char) in metrics.cmap:
                    total += metrics.advances[metrics.cmap[ord(char)]] / metrics.units
                    break
            else:
                total += primary.notdef / primary.units
        return total * size

    def runs(
        self, text: str, family: str, *, bold: bool = False, italic: bool = False
    ) -> list[tuple[str, str]]:
        """Split ``text`` into (family, text) runs: characters that ``family`` lacks but
        ``DEFAULT_FAMILY`` has become ``DEFAULT_FAMILY`` runs, as ``measure`` assumes.

        libass falls back to installed fonts only, never to fonts embedded in the script, so the
        renderer names the fallback font itself (Noto Sans Hebrew, for one, has no comma).
        Zero-width characters (marks, format characters) stay in the run of the character
        before them: a font switch must never separate an escaped backslash from its U+2060
        WORD JOINER, or a combining mark from its base letter.
        """
        primary = self._load(family, bold, italic)
        fallback = self._load(DEFAULT_FAMILY, bold, italic)
        result: list[tuple[str, str]] = []
        for char in text:
            if result and unicodedata.category(char) in ZERO_WIDTH:
                result[-1] = (result[-1][0], result[-1][1] + char)
                continue
            code = ord(char)
            lacking = primary and fallback and code not in primary.cmap and code in fallback.cmap
            use = DEFAULT_FAMILY if lacking else family
            if result and result[-1][0] == use:
                result[-1] = (use, result[-1][1] + char)
            else:
                result.append((use, char))
        return result

    def available(self) -> list[FontInfo]:
        """Every installed family plus every configured one, with the scripts each covers."""
        infos = {}
        for faces in self._index.values():
            face = _pick(faces, False, False)
            cmap = self._metrics_of(face).cmap
            scripts = [s.value for s, char in _SAMPLES.items() if ord(char) in cmap]
            infos[face.family.casefold()] = FontInfo(
                family=face.family, scripts=scripts, file=face.path.name, available=True
            )
        for family in (*DEFAULT_FONTS.values(), *self.overrides.values()):
            infos.setdefault(
                family.casefold(), FontInfo(family=family, scripts=[], file=None, available=False)
            )
        return sorted(infos.values(), key=lambda info: info.family.casefold())

    def subsets(
        self, used: Mapping[tuple[str, bool, bool], Iterable[str]]
    ) -> list[tuple[str, bytes]]:
        """Subset font files for embedding: ``used`` maps (family, bold, italic) to the text
        drawn in it. Returns (ASS font name, font bytes) per resolved face, sorted by name;
        families that are not installed are skipped (the player falls back to its own fonts),
        and so are faces whose licence forbids embedding (OS/2 ``fsType``).
        """
        chars: dict[_Face, set[str]] = {}
        for (family, bold, italic), text in used.items():
            face = self._face(family, bold, italic)
            if face:
                chars.setdefault(face, set()).update(text)
        subsets = (_subset(face, "".join(sorted(c))) for face, c in chars.items())
        return sorted(item for item in subsets if item)

    @cached_property
    def _index(self) -> dict[str, dict[tuple[bool, bool], _Face]]:
        """casefolded family -> {(bold, italic): face}; the first file found wins."""
        index: dict[str, dict[tuple[bool, bool], _Face]] = {}
        for folder in self.font_dirs:
            if not folder.is_dir():
                continue
            for path in sorted(folder.rglob("*")):
                if path.suffix.lower() in _FONT_SUFFIXES and path.is_file():
                    for face in _scan(path):
                        index.setdefault(face.family.casefold(), {}).setdefault(
                            (face.bold, face.italic), face
                        )
        return index

    def _face(self, family: str, bold: bool, italic: bool) -> _Face | None:
        faces = self._index.get(family.casefold())
        return _pick(faces, bold, italic) if faces else None

    def _load(self, family: str, bold: bool, italic: bool) -> _Metrics | None:
        face = self._face(family, bold, italic)
        return self._metrics_of(face) if face else None

    def _metrics_of(self, face: _Face) -> _Metrics:
        if face not in self._metrics:
            with face.path.open("rb") as handle:
                font = TTFont(handle, fontNumber=face.number, lazy=True)
                os2 = font.get("OS/2")
                height = os2.usWinAscent + os2.usWinDescent if os2 else 0
                if not height:
                    height = font["hhea"].ascent - font["hhea"].descent
                advances = {name: width for name, (width, _) in font["hmtx"].metrics.items()}
                self._metrics[face] = _Metrics(
                    cmap=font.getBestCmap() or {},
                    advances=advances,
                    units=height,
                    notdef=advances[font.getGlyphOrder()[0]],
                )
        return self._metrics[face]


def _pick(faces: Mapping[tuple[bool, bool], _Face], bold: bool, italic: bool) -> _Face:
    """The requested style, else the nearest one (a player synthesises the missing style)."""
    keys = ((bold, italic), (not bold, italic), (bold, not italic), (not bold, not italic))
    return next(faces[key] for key in keys if key in faces)


def _scan(path: Path) -> list[_Face]:
    """Faces in one font file; an unreadable file is logged and skipped."""
    try:
        with path.open("rb") as handle:
            if path.suffix.lower() in (".ttc", ".otc"):
                return _faces(path, TTCollection(handle, lazy=True).fonts)
            return _faces(path, [TTFont(handle, lazy=True)])
    except Exception as exc:  # fontTools raises many types for a corrupt file
        log.warning("skipping unreadable font file %s: %s", path.name, exc)
        return []


def _faces(path: Path, fonts: Sequence[TTFont]) -> list[_Face]:
    faces = []
    for number, font in enumerate(fonts):
        family = font["name"].getDebugName(1)
        style = font["head"].macStyle
        if family:
            faces.append(_Face(family, path, number, bool(style & 1), bool(style & 2)))
    return faces


@cache
def _presentation_forms() -> dict[int, frozenset[str]]:
    """Arabic presentation forms (and the lam-alef ligatures) -> the letters they draw.

    Renderers that run libass with simple shaping (ffmpeg's ``subtitles`` filter among them) join
    Arabic letters by mapping them to these code points instead of using the font's GSUB, so an
    embedded subset must keep them or the Arabic text disappears.
    """
    forms = {}
    for code in (*range(0xFB50, 0xFC00), *range(0xFE70, 0xFF00)):
        kind, *letters = unicodedata.decomposition(chr(code)).split() or [""]
        if kind in ("<initial>", "<medial>", "<final>", "<isolated>"):
            forms[code] = frozenset(chr(int(letter, 16)) for letter in letters)
    return forms


def _subset(face: _Face, text: str) -> tuple[str, bytes] | None:
    """The subset of ``face`` drawing ``text``, or None when the font's OS/2 ``fsType`` forbids
    embedding a subset: Restricted License (usage bits 0x0002), No subsetting (0x0100) or bitmap
    embedding only (0x0200). Whole unsubsetted files are never embedded instead, because a whole
    CJK font can be many megabytes."""
    with face.path.open("rb") as handle:
        font = TTFont(handle, fontNumber=face.number, recalcTimestamp=False, lazy=False)
    fs_type = font["OS/2"].fsType if "OS/2" in font else 0
    if fs_type & 0x000F == 0x0002 or fs_type & 0x0300:
        log.warning(
            "not embedding %s: its licence forbids embedding (fsType %#06x)", face.family, fs_type
        )
        return None
    options = subset.Options()
    options.hinting = False
    options.name_IDs = _EMBED_NAME_IDS
    subsetter = subset.Subsetter(options)
    letters = set(text)
    forms = {code for code, base in _presentation_forms().items() if base <= letters}
    subsetter.populate(unicodes={ord(char) for char in letters} | forms)
    subsetter.subset(font)
    data = io.BytesIO()
    font.save(data)
    style = ("B" if face.bold else "") + ("I" if face.italic else "")
    extension = "otf" if "CFF " in font or "CFF2" in font else "ttf"
    return f"{face.family.replace(' ', '')}_{style}0.{extension}", data.getvalue()


def _encode(data: bytes) -> str:
    """SSA/ASS font encoding: each 3 bytes become 4 characters (6 bits + 33), lines of 80."""
    chars = bytearray()
    for start in range(0, len(data), 3):
        chunk = data[start : start + 3]
        value = int.from_bytes(chunk.ljust(3, b"\0"))
        chars += bytes((value >> shift & 63) + 33 for shift in (18, 12, 6, 0))[: len(chunk) + 1]
    text = chars.decode("ascii")
    return "\n".join(text[i : i + 80] for i in range(0, len(text), 80))


def embed_fonts_section(fonts: Iterable[tuple[str, bytes]]) -> str:
    """A complete ``[Fonts]`` section (ending in a blank line) embedding ``fonts`` as
    (file name, font bytes) pairs, or "" when there are none.
    """
    body = "".join(f"fontname: {name}\n{_encode(data)}\n" for name, data in fonts)
    return f"[Fonts]\n{body}\n" if body else ""

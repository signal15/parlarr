"""Indic scripts: IAST, ISO 15919, Harvard-Kyoto and ITRANS with indic-transliteration, and the
schwa deletion of Hindi, Marathi, Nepali, Punjabi, Gujarati and Bengali (the inherent a they do
not pronounce: Gujarati kem, ābhār, karjo).

Schwa deletion runs on the Indic text before transliteration by adding a virama where the vowel
is silent: at the end of a word of more than one syllable (except after a conjunct ending in y, r,
l or v: mitra, samudra; Bengali keeps it after every conjunct: śabda) and inside a word in the
context V C_a C V, scanned from the right so two neighbouring schwas are never both dropped
(samajhnā, lar̤kā, bacpan, but namaste). Bengali spelling does not show where a final a is
spoken, and it is in many common verbs and adjectives: ছিল (said chhilo), করল (korlo), বলত
(bolto), হল (holo), ভাল (bhalo), বড় (boro) and ছোট (chhoto) come out chil, karal, balat, hal,
bhāl, bar̤ and choṭ. So Bengali has LLM authority (registry.AUTHORITIES) and this reading only
cross-checks it.

Tamil and Bengali go through Devanagari by code-point offset (the blocks share a layout): the
library's Tamil scheme reads every stop as voiced and aspirated, and its Bengali scheme writes ব
as v (Bengali has one letter, ba) and leaves a decomposed nukta (য + ় for য়) in the output.
Gurmukhi and Oriya nukta letters are composed (ਸ + ਼ to ਸ਼), the form the library knows;
Oriya wa (ୱ), which the library lacks, is read as va (ଵ), and its IAST ẏ for ୟ is y; Malayalam
chillus become consonant + virama; Sinhala æ, ǣ, the prenasalised letters (n̆d) and f are written
here. The Dravidian scripts and Sinhala take ḷ and ḻ from ISO 15919 in IAST too
(ള ḷ, ഴ ḻ). Danda and double danda become a full stop, the punctuation line B uses everywhere
else, the zero-width joiner and non-joiner are dropped, and the library's IAST "~" for
candrabindu becomes m̐. A combining mark the library leaves in an Indic script is removed,
so line B never shows a dotted circle; a letter, digit or sign it leaves is kept, never silently
dropped, and logged once.
"""

import importlib
import logging
import re
import unicodedata
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from types import ModuleType
from typing import ClassVar

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold

logger = logging.getLogger(__name__)

LANGUAGES = ("hi", "mr", "ne", "sa", "bn", "pa", "gu", "or", "ta", "te", "kn", "ml", "si")
SCHWA_DELETION = frozenset({"hi", "mr", "ne", "pa", "gu", "bn"})
DRAVIDIAN = frozenset({"ta", "te", "kn", "ml", "si"})  # ISO 15919 is their default scheme
_SOURCE = {
    **dict.fromkeys(("hi", "mr", "ne", "sa"), "devanagari"),
    "bn": "devanagari",  # after _via_devanagari
    "pa": "gurmukhi",
    "gu": "gujarati",
    "or": "oriya",
    "ta": "devanagari",  # after _via_devanagari
    "te": "telugu",
    "kn": "kannada",
    "ml": "malayalam",
    "si": "sinhala",
}
_TARGET = {
    "indic.iast": "iast",
    "indic.iso15919": "iso",
    "indic.hk": "hk",
    "indic.itrans": "itrans",
}
# Dandas become full stops; the zero-width joiner and non-joiner only choose a glyph form (ශ්‍රී,
# র‍্য) and would reach line B as invisible characters or, in ISO 15919, as a literal "{}".
_DANDA = str.maketrans({"।": ".", "॥": ".", "\u200c": None, "\u200d": None})
# Tamil letters Devanagari has only for Tamil (ऩ ऱ ऴ); Harvard-Kyoto and ITRANS lack them.
_ASCII_TAMIL = str.maketrans({"ऩ": "न", "ऱ": "र", "ऴ": "ळ"})
_BLOCK = {"ta": 0x0B80, "bn": 0x0980}  # scripts read through Devanagari
# Consonant + nukta -> the precomposed letter, which the library reads in Gurmukhi and Oriya (NFC
# decomposes them; in Devanagari the library reads the decomposed form).
_NUKTA_LETTERS = {
    unicodedata.normalize("NFD", chr(code)): chr(code)
    for code in (*range(0x0A00, 0x0A80), *range(0x0B00, 0x0B80))
    if unicodedata.decomposition(chr(code)).endswith(("0A3C", "0B3C"))
}
_NUKTA_LETTER = re.compile("|".join(_NUKTA_LETTERS))
_MALAYALAM = str.maketrans(
    {
        **dict(zip("ൺൻർൽൾൿൔൕൖ", ("ണ്", "ന്", "ര്", "ല്", "ള്", "ക്", "മ്", "യ്", "ഴ്"), strict=True)),
        "ൎ": "ര്",  # dot reph
        "ൗ": "ൌ",  # the au sign of the reformed spelling
    }
)
# Sinhala letters the library does not know, as private-use markers it passes through and
# _SINHALA_LATIN replaces: æ and ǣ (a vowel sign follows its consonant's virama), the
# prenasalised (sanyaka) letters as a nasal marker before the plain letter, f as a marked p.
_SINHALA = str.maketrans(
    {
        "ැ": "්", "ෑ": "්", "ඇ": "", "ඈ": "",
        "ඟ": "ග", "ඦ": "ජ", "ඬ": "ඩ", "ඳ": "ද", "ඹ": "බ",
        "ෆ": "ප",
    }
)  # fmt: skip
_SINHALA_LATIN = {"": "æ", "": "ǣ", "": "n̆", "": "m̆"}
_SINHALA_ASCII = {"": "ae", "": "ae", "": "n", "": "m"}
_LEFTOVER = re.compile("[ऀ-෿]")

# Offsets within a 128-code-point Brahmic block (Devanagari layout, shared by its siblings).
_CONSONANT = frozenset(range(0x15, 0x3A)) | frozenset(range(0x58, 0x60))
_VOWEL_SIGN = frozenset(range(0x3E, 0x4D)) | {0x62, 0x63}
_NUKTA, _VIRAMA = 0x3C, 0x4D
_SEMIVOWELS = frozenset({0x2F, 0x30, 0x32, 0x35})  # y r l v: a final conjunct keeps its a
_INDEPENDENT = frozenset(range(0x05, 0x15)) | {0x60, 0x61}
_MARKS = frozenset({0x01, 0x02, 0x03})


@cache
def _sanscript() -> ModuleType:
    with warnings.catch_warnings():
        # The library reads its scheme files with codecs.open, deprecated since Python 3.14.
        warnings.simplefilter("ignore", DeprecationWarning)
        return importlib.import_module("indic_transliteration.sanscript")


def _offset(char: str) -> int | None:
    code = ord(char)
    return code & 0x7F if 0x0900 <= code <= 0x0DFF else None


@dataclass
class _Unit:
    kind: str  # C consonant, V independent vowel, M anusvara/candrabindu/visarga, - other
    start: int
    end: int  # after the consonant's nukta: where a virama goes
    vowel: str = ""  # consonants: "a" (inherent), "sign", "virama" or "cut" (schwa deleted)

    @property
    def voiced(self) -> bool:  # ends in a vowel sound
        return self.kind in ("V", "M") or self.vowel in ("a", "sign")


def delete_schwa(word: str, *, bengali: bool = False) -> str:
    """Add a virama after each consonant whose inherent vowel Hindi-type speech drops; Bengali
    keeps a final one after every conjunct."""
    units: list[_Unit] = []
    i = 0
    while i < len(word):
        off = _offset(word[i])
        if off in _CONSONANT:
            end = i + 1 + int(i + 1 < len(word) and _offset(word[i + 1]) == _NUKTA)
            nxt = _offset(word[end]) if end < len(word) else None
            vowel = "virama" if nxt == _VIRAMA else "sign" if nxt in _VOWEL_SIGN else "a"
            units.append(_Unit("C", i, end, vowel))
            i = end + (vowel != "a")
            continue
        units.append(_Unit("V" if off in _INDEPENDENT else "M" if off in _MARKS else "-", i, i + 1))
        i += 1
    letters = [unit for unit in units if unit.kind != "-"]
    if letters and sum(unit.kind == "V" or unit.vowel in ("a", "sign") for unit in units) > 1:
        last = letters[-1]
        n = units.index(last)
        conjunct = n > 0 and units[n - 1].vowel == "virama"
        keep = conjunct and (bengali or _offset(word[last.start]) in _SEMIVOWELS)
        if last.vowel == "a" and not keep:
            last.vowel = "cut"
    for n in range(len(units) - 2, 0, -1):
        unit, after = units[n], units[n + 1]
        if unit.vowel == "a" and after.kind == "C" and units[n - 1].voiced and after.voiced:
            unit.vowel = "cut"
    out = word
    for unit in reversed(units):
        if unit.vowel == "cut":
            virama = chr((ord(word[unit.start]) & ~0x7F) + _VIRAMA)
            out = out[: unit.end] + virama + out[unit.end :]
    return out


def _via_devanagari(text: str, block: int) -> str:
    """Letters, signs and digits of a Brahmic block moved to Devanagari (Bengali khanda ta is
    t with a virama)."""
    text = text.replace("ৎ", "ত্")
    return "".join(chr(ord(c) - block + 0x0900) if 1 <= ord(c) - block < 0x70 else c for c in text)


def romanize(token: str, *, language: str, scheme: str) -> str:
    sanscript = _sanscript()
    ascii_only = scheme in ("indic.hk", "indic.itrans")
    # NFC splits the precomposed nukta letters (composition exclusions) and joins split vowels.
    text = unicodedata.normalize("NFC", token).translate(_DANDA)
    if language in _BLOCK:
        text = _via_devanagari(text, _BLOCK[language])
        if language == "ta" and ascii_only:
            text = text.translate(_ASCII_TAMIL)
    elif language in ("pa", "or"):
        text = _NUKTA_LETTER.sub(lambda pair: _NUKTA_LETTERS[pair[0]], text)
        if language == "or":  # wa (ୱ, the letter Oriya writes) is the library's va (ଵ)
            text = text.replace("ୱ", "ଵ")
    elif language == "ml":
        text = text.translate(_MALAYALAM)
    elif language == "si":
        text = text.translate(_SINHALA)
    if language in SCHWA_DELETION:
        text = re.sub(r"\S+", lambda word: delete_schwa(word[0], bengali=language == "bn"), text)
    out = str(sanscript.transliterate(text, _SOURCE[language], _TARGET[scheme]))
    if scheme == "indic.iast":
        # The library writes candrabindu as "~" in IAST; IAST itself uses m with a candrabindu.
        out = out.replace("~", "m\u0310")
        if language in DRAVIDIAN:  # ISO 15919's ḷ and ḻ for the retroflex and Tamil l
            out = out.replace("ḻ", "ḷ").replace("l\u0324", "ḻ")
        elif language == "or":  # ୟ is IAST y; the library writes ISO 15919's ẏ
            out = out.replace("ẏ", "y")
    if language == "si":
        out = out.replace("\ue004p", "f")
        for marker, latin in (_SINHALA_ASCII if ascii_only else _SINHALA_LATIN).items():
            out = out.replace(marker, latin)
    return _LEFTOVER.sub(lambda char: _leftover(char[0], scheme), out)


def _leftover(char: str, scheme: str) -> str:
    """An Indic character the library left: a combining mark is dropped (alone it shows a dotted
    circle), anything else is kept. Either way it is logged once per scheme."""
    mark = unicodedata.category(char).startswith("M")
    _log_unmapped(char, scheme, mark)
    return "" if mark else char


@cache
def _log_unmapped(char: str, scheme: str, mark: bool) -> None:
    logger.warning(
        "indic-transliteration has no %s form for U+%04X %s; line B %s",
        scheme,
        ord(char),
        unicodedata.name(char, "unnamed"),
        "drops the mark" if mark else "keeps the character",
    )


class IndicTransliterator:
    languages = frozenset(LANGUAGES)
    schemes = (
        SchemeInfo(
            "indic.iast",
            "IAST",
            "International Alphabet of Sanskrit Transliteration (ā, ś, ṣ, ṭ, ṃ).",
            LANGUAGES,
        ),
        SchemeInfo(
            "indic.iso15919",
            "ISO 15919",
            "ISO transliteration for every Brahmic script; marks long ē and ō (namastē).",
            LANGUAGES,
        ),
        SchemeInfo(
            "indic.hk",
            "Harvard-Kyoto",
            "ASCII only, capitals for long vowels and retroflexes (namaste, kahA~).",
            LANGUAGES,
        ),
        SchemeInfo(
            "indic.itrans",
            "ITRANS",
            "ASCII scheme used for typing Indic text (kahA.N, shabda).",
            LANGUAGES,
        ),
    )
    default_scheme = "indic.iast"
    authority = TranslitAuthority.LIBRARY
    requires = ("indic_transliteration",)

    _HINTS: ClassVar[dict[str, str]] = {
        "indic.iast": "IAST (ā ī ū ṛ ṃ ḥ ṅ ñ ṭ ḍ ṇ ś ṣ)",
        "indic.iso15919": "ISO 15919 (ā ē ō ṁ ṅ ñ ṭ ḍ ṇ ś ṣ)",
        "indic.hk": "Harvard-Kyoto (A I U R M H G J T D N z S; ASCII only)",
        "indic.itrans": "ITRANS (aa ii uu RRi M H ~N ~n T D N sh Sh; ASCII only)",
    }

    def prompt_hint(self, scheme: str) -> str:
        return (
            f"Write `translit` in {self._HINTS[scheme]}, keeping each token's punctuation in "
            "Latin form (a danda as a full stop). For Hindi, Marathi, Nepali, Punjabi, Gujarati "
            "and Bengali leave out the inherent a where it is not pronounced (kal, samajhnā, but "
            "mitra; Gujarati kem; Bengali jal, but chila for ছিল)."
        )

    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool:
        return False

    def tokenize(self, text: str) -> list[str]:
        return text.split()

    def transliterate(
        self,
        tokens: Sequence[str],
        *,
        language: str,
        scheme: str,
        vocalized: Sequence[str] | None = None,
    ) -> list[str]:
        return [romanize(token, language=language, scheme=scheme) for token in tokens]

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return fold(llm) == fold(library)

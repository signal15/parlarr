"""Japanese: readings from SudachiPy with its core dictionary, written as modified Hepburn or
Kunrei-shiki romaji, hiragana or katakana. The LLM resolves readings and is line B; the library
reading cross-checks it.

The romaji writer follows cutlet's conventions: macrons (Hepburn) or circumflexes (Kunrei) for
long vowels inside a word, but not for a verb's final う (思う omou); the particles は, へ and を
as wa, e and o, and the final は of こんにちは and こんばんは as wa; a doubled consonant for っ
(tch before ch in Hepburn); n' before a vowel or y.

SudachiDict gives some common words their formal or written reading (私 watakushi, 日本
nippon); _EVERYDAY replaces those with the reading of everyday speech, which the LLM writes.
"""

import importlib
import re
import threading
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any, ClassVar

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold, latin_punct

HEPBURN, KUNREI, HIRAGANA, KATAKANA = "ja.hepburn", "ja.kunrei", "ja.hiragana", "ja.katakana"

_ROWS = {
    "": "アイウエオ",
    "k": "カキクケコ",
    "g": "ガギグゲゴ",
    "s": "サシスセソ",
    "z": "ザジズゼゾ",
    "t": "タチツテト",
    "d": "ダヂヅデド",
    "n": "ナニヌネノ",
    "h": "ハヒフヘホ",
    "b": "バビブベボ",
    "p": "パピプペポ",
    "m": "マミムメモ",
    "r": "ラリルレロ",
}
_KUNREI = {
    kana: consonant + vowel
    for consonant, row in _ROWS.items()
    for kana, vowel in zip(row, "aiueo", strict=True)
} | {
    "ヤ": "ya", "ユ": "yu", "ヨ": "yo", "ワ": "wa", "ヰ": "i", "ヱ": "e", "ヲ": "o", "ン": "n",
    "ヴ": "vu", "ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o", "ヮ": "wa", "ヂ": "zi",
    "ヅ": "zu",
}  # fmt: skip
_HEPBURN = _KUNREI | {
    "シ": "shi", "ジ": "ji", "チ": "chi", "ツ": "tsu", "フ": "fu", "ヂ": "ji", "ヅ": "zu",
}  # fmt: skip
_SMALL_Y = {"ャ": "ya", "ュ": "yu", "ョ": "yo"}
_SMALL_VOWELS = {"ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o"}
_LONG = {
    False: dict(zip("aiueo", "āīūēō", strict=True)),
    True: dict(zip("aiueo", "âîûêô", strict=True)),
}
_MERGE = {("a", "a"), ("u", "u"), ("e", "e"), ("o", "o"), ("o", "u")}
_GREETINGS = frozenset({"こんにちは", "こんばんは"})  # the final は is read wa
# Everyday readings for words whose dictionary reading is formal or written; 何 reads nani before
# を, が and も (nan before だ, です, の).
_EVERYDAY = {"私": "ワタシ", "日本": "ニホン", "明日": "アシタ", "言う": "イウ"}
_NANI_BEFORE = frozenset({"を", "が", "も"})
_JAPANESE = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿]")


_LOCK = threading.Lock()  # a Sudachi tokenizer cannot be used by two threads at once


@cache
def _tokenizer() -> Any:
    return importlib.import_module("sudachipy").Dictionary(dict="core").tokenizer()


@dataclass(frozen=True)
class Morpheme:
    surface: str
    reading: str  # katakana
    pos: str  # first part-of-speech field, e.g. "動詞"


@dataclass
class _Mora:
    text: str
    morpheme: int
    vowel: str = ""  # a bare vowel kana (ア イ ウ エ オ) that may lengthen the one before
    kind: str = "kana"  # "kana", "sokuon", "long", "n", "literal"


def to_katakana(text: str) -> str:
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


def to_hiragana(text: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)


def _moras(morphemes: Sequence[Morpheme], kunrei: bool) -> list[_Mora]:
    table = _KUNREI if kunrei else _HEPBURN
    moras: list[_Mora] = []
    for n, morpheme in enumerate(morphemes):
        kana = to_katakana(morpheme.reading)
        if not _JAPANESE.search(morpheme.surface) or not kana:
            moras.append(_Mora(latin_punct(morpheme.surface), n, kind="literal"))
            continue
        if morpheme.pos == "助詞" and kana in ("ハ", "ヘ"):
            moras.append(_Mora("wa" if kana == "ハ" else "e", n))
            continue
        if morpheme.surface in _GREETINGS and kana.endswith("ハ"):
            kana = kana[:-1] + "ワ"
        for char in kana:
            prev = moras[-1] if moras and moras[-1].morpheme == n else None
            if char in _SMALL_Y and prev is not None and prev.kind == "kana":
                stem = prev.text[:-1]
                y = _SMALL_Y[char]
                prev.text = stem + (y[1:] if not kunrei and stem.endswith(("sh", "ch", "j")) else y)
                prev.vowel = ""
            elif char in _SMALL_VOWELS and prev is not None and prev.kind == "kana":
                stem = prev.text[:-1] or {"u": "w", "i": "y"}.get(prev.text, "")
                prev.text, prev.vowel = stem + _SMALL_VOWELS[char], ""
            elif char == "ッ":
                moras.append(_Mora("", n, kind="sokuon"))
            elif char == "ー":
                moras.append(_Mora("", n, kind="long"))
            elif char == "ン":
                moras.append(_Mora("n", n, kind="n"))
            elif char in table:
                vowel = table[char] if char in "アイウエオ" else ""
                moras.append(_Mora(table[char], n, vowel=vowel))
            else:
                moras.append(_Mora(char, n, kind="literal"))
    return moras


def romanize(morphemes: Sequence[Morpheme], *, kunrei: bool = False) -> str:
    """Romaji of one word (its morphemes in order)."""
    moras = _moras(morphemes, kunrei)
    long = _LONG[kunrei]
    out: list[str] = []

    def lengthen() -> bool:
        if out and out[-1] and out[-1][-1] in long:
            out[-1] = out[-1][:-1] + long[out[-1][-1]]
            return True
        return False

    for k, mora in enumerate(moras):
        nxt = moras[k + 1] if k + 1 < len(moras) else None
        if mora.kind == "sokuon":
            following = nxt.text if nxt is not None and nxt.kind == "kana" else ""
            if following[:1].isalpha() and following[0] not in "aiueo":
                out.append("t" if following.startswith("ch") and not kunrei else following[0])
            continue
        if mora.kind == "long":
            lengthen()
            continue
        prev = moras[k - 1] if k else None
        if (
            mora.vowel
            and prev is not None
            and prev.morpheme == mora.morpheme
            and prev.kind == "kana"
            and out
            and (out[-1][-1:], mora.vowel) in _MERGE
            and not _verb_ending(morphemes, moras, k)
            and lengthen()
        ):
            continue
        if mora.kind == "n" and nxt is not None and nxt.kind == "kana" and nxt.text[:1] in "aiueoy":
            out.append("n'")
            continue
        out.append(mora.text)
    return "".join(out)


def _verb_ending(morphemes: Sequence[Morpheme], moras: Sequence[_Mora], k: int) -> bool:
    """The mora is the final う of a verb (思う omou, not omō)."""
    mora = moras[k]
    last = k + 1 == len(moras) or moras[k + 1].morpheme != mora.morpheme
    return mora.vowel == "u" and last and morphemes[mora.morpheme].pos == "動詞"


def _long_vowels(text: str) -> str:
    """Comparison form of romaji: long vowels, ou and m before labials written alike."""
    plain = re.sub(r"([aeiou])\1", r"\1", fold(text)).replace("ou", "o")
    return re.sub(r"m(?=[bmp])", "n", plain)


def _kana(text: str) -> str:
    """Comparison form of kana: hiragana, voicing marks kept (が is not か), without punctuation
    or spaces."""
    return "".join(c for c in to_hiragana(unicodedata.normalize("NFKC", text)) if c.isalnum())


class JapaneseTransliterator:
    languages = frozenset({"ja"})
    schemes = (
        SchemeInfo(HEPBURN, "Hepburn", "Modified Hepburn romaji with macrons (kyō).", ("ja",)),
        SchemeInfo(KUNREI, "Kunrei-shiki", "ISO 3602 romaji with circumflexes (kyô).", ("ja",)),
        SchemeInfo(HIRAGANA, "Hiragana", "The reading of each word in hiragana.", ("ja",)),
        SchemeInfo(KATAKANA, "Katakana", "The reading of each word in katakana.", ("ja",)),
    )
    default_scheme = HEPBURN
    authority = TranslitAuthority.LLM
    requires = ("sudachipy", "sudachidict_core")

    _HINTS: ClassVar[dict[str, str]] = {
        HEPBURN: "modified Hepburn romaji with macrons for long vowels (kyō, tōkyō) and the "
        "particles は, へ and を as wa, e and o",
        KUNREI: "Kunrei-shiki romaji (si, ti, tu, hu, sya) with circumflexes for long vowels "
        "(kyô) and the particles は, へ and を as wa, e and o",
        HIRAGANA: "the reading of each token in hiragana",
        KATAKANA: "the reading of each token in katakana",
    }

    def analyze(self, text: str) -> list[tuple[int, Morpheme]]:
        """(start offset, morpheme) for ``text``, in long-unit mode (SplitMode.C)."""
        mode = importlib.import_module("sudachipy").SplitMode.C
        with _LOCK:
            found = _tokenizer().tokenize(text, mode)
            morphemes = [
                (
                    int(m.begin()),
                    str(m.surface()),
                    str(m.reading_form()),
                    str(m.part_of_speech()[0]),
                )
                for m in found
            ]
        out = []
        for n, (start, surface, reading, pos) in enumerate(morphemes):
            following = morphemes[n + 1][1] if n + 1 < len(morphemes) else ""
            if surface == "何" and following in _NANI_BEFORE:
                reading = "ナニ"
            out.append((start, Morpheme(surface, _EVERYDAY.get(surface, reading), pos)))
        return out

    def prompt_hint(self, scheme: str) -> str:
        return f"Write `translit` in {self._HINTS[scheme]}, keeping each token's punctuation."

    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool:
        return False

    def tokenize(self, text: str) -> list[str]:
        return [m.surface for _, m in self.analyze(text) if not m.surface.isspace()]

    def _by_token(self, tokens: Sequence[str]) -> list[list[Morpheme]]:
        """Morphemes of each token, analysed in the context of the whole line; a token whose
        morphemes cross its edges is analysed alone."""
        ends, offset = [], 0
        for token in tokens:
            offset += len(token)
            ends.append(offset)
        groups: list[list[Morpheme]] = [[] for _ in tokens]
        crossing: set[int] = set()
        n = 0
        for start, morpheme in self.analyze("".join(tokens)):
            while n < len(tokens) - 1 and start >= ends[n]:
                n += 1
            groups[n].append(morpheme)
            if start + len(morpheme.surface) > ends[n]:
                crossing.update(range(n, len(tokens)))
        for i in crossing:
            groups[i] = [m for _, m in self.analyze(tokens[i])]
        return groups

    def transliterate(
        self,
        tokens: Sequence[str],
        *,
        language: str,
        scheme: str,
        vocalized: Sequence[str] | None = None,
    ) -> list[str]:
        out = []
        for token, morphemes in zip(tokens, self._by_token(tokens), strict=True):
            if not _JAPANESE.search(token):
                out.append(token if scheme in (HIRAGANA, KATAKANA) else latin_punct(token))
            elif scheme in (HIRAGANA, KATAKANA):
                kana = "".join(
                    to_katakana(m.reading) if _JAPANESE.search(m.surface) else m.surface
                    for m in morphemes
                )
                out.append(to_hiragana(kana) if scheme == HIRAGANA else kana)
            else:
                out.append(romanize(morphemes, kunrei=scheme == KUNREI) or token)
        return out

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        if scheme in (HIRAGANA, KATAKANA):
            return _kana(llm) == _kana(library)
        return _long_vowels(llm) == _long_vowels(library)

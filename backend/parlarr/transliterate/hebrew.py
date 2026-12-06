"""Hebrew: SBL general-purpose and practical Israeli romanisation, written from the niqqud the
translation model restores (``transliteration.vowel_restoration``).

Like Arabic, Hebrew is written without vowels; the LLM supplies the pointed form (``vocalized``)
and stays the authority, this module cross-checks it (Nakdan is a remote service, not a library,
so it is not used). Both schemes follow modern pronunciation: begadkefat letters are spirantised
without dagesh (v, kh, f), a word-initial shva is "e", alef and ayin are written ' inside a word
before a vowel (me'od, pit'om) and dropped at the start of a word, and a patah under a final het
or ayin is read before it (ruakh). SBL general-purpose writes q for qof, ts for tsadi, doubles a
letter with dagesh forte (a dagesh after a full vowel, not after a shva or hataf and not on
the last letter: rabbah, shabbat, hashshanah, but shetayim, at) and keeps the
final he after a (Torah) and an ayin that closes a syllable (shama'); the practical scheme writes
k, tz, a single letter and drops both. A vav with dagesh and no vowel of its own is shuruk u
wherever it stands (ba'u); with a vowel it is a doubled v (khavvah). Without niqqud the reading
is consonantal, with vav and yod as vowels between consonants.
"""

import unicodedata
from collections.abc import Sequence
from typing import ClassVar

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.arabic import skeleton
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority

SBL, PRACTICAL = "he.sbl", "he.practical"

_CONSONANTS = {
    "א": "'", "ב": "v", "ג": "g", "ד": "d", "ה": "h", "ו": "v", "ז": "z", "ח": "kh", "ט": "t",
    "י": "y", "כ": "kh", "ך": "kh", "ל": "l", "מ": "m", "ם": "m", "נ": "n", "ן": "n", "ס": "s",
    "ע": "'", "פ": "f", "ף": "f", "צ": "ts", "ץ": "ts", "ק": "q", "ר": "r", "ש": "sh", "ת": "t",
}  # fmt: skip
_HARD = {"ב": "b", "כ": "k", "ך": "k", "פ": "p", "ף": "p"}  # with dagesh
_GERESH = {"ג": "j", "ז": "zh", "צ": "ch", "ץ": "ch"}  # loan sounds: ג׳ j
_VOWELS = {
    "ְ": "e", "ֱ": "e", "ֲ": "a", "ֳ": "o", "ִ": "i", "ֵ": "e",
    "ֶ": "e", "ַ": "a", "ָ": "a", "ֹ": "o", "ֺ": "o", "ֻ": "u",
    "ׇ": "o",
}  # fmt: skip
_SHVA, _PATAH, _QAMATS, _HOLAM, _DAGESH = "ְ", "ַ", "ָ", "ֹ", "ּ"
_SIN_DOT = "ׂ"
_REDUCED = frozenset("ְֱֲֳ")  # shva and the hatafs: a dagesh after them is lene
_PUNCT = str.maketrans({"־": "-", "׃": ".", "״": '"', "׳": "'"})


def _units(token: str) -> list[tuple[str, frozenset[str]]]:
    """Letters with their points (vowels, dagesh, shin/sin dots); a geresh is kept as a mark."""
    units: list[tuple[str, set[str]]] = []
    for char in unicodedata.normalize("NFD", token):
        if (
            (unicodedata.category(char) == "Mn" or char in "׳'")
            and units
            and units[-1][0] in (_CONSONANTS)
        ):
            units[-1][1].add(char)
        else:
            units.append((char, set()))
    return [(letter, frozenset(marks)) for letter, marks in units]


def _vowel(marks: frozenset[str]) -> str:
    return next((_VOWELS[m] for m in marks if m in _VOWELS), "")


def romanize(token: str, *, practical: bool = False) -> str:
    """One token, pointed or not, in SBL general-purpose or the practical scheme."""
    units = _units(token)
    pointed = any(  # a shuruk is a vowel too (הוּא)
        marks & set(_VOWELS) or (letter == "ו" and _DAGESH in marks) for letter, marks in units
    )
    letters = [n for n, (letter, _) in enumerate(units) if letter in _CONSONANTS]

    def shaped(at: int) -> bool:
        """A vav with dagesh and no vowel point, which looks like a shuruk."""
        if at >= len(units):
            return False
        letter, marks = units[at]
        return letter == "ו" and _DAGESH in marks and not _vowel(marks)

    def shuruk(at: int) -> bool:
        """A shuruk-shaped vav is the vowel u, not a consonant. In a doubled vav (צִוּוּ) the
        first one is the consonant v with dagesh forte and the second the shuruk. A flat
        look-ahead, not recursion: untrusted text may hold any number of them in a row."""
        return shaped(at) and not shaped(at + 1)

    out: list[str] = []
    reduced = False  # the last vowel written came from a shva or a hataf
    for n, (letter, marks) in enumerate(units):
        if letter not in _CONSONANTS:
            out.append(letter.translate(_PUNCT))
            reduced = False
            continue
        first, final = n == letters[0], n == letters[-1]
        prev = "".join(out)
        vowel = _vowel(marks)
        after_vowel = prev[-1:] in ("a", "e", "i", "o", "u")
        forte = after_vowel and not reduced and not final
        reduced = bool(marks & _REDUCED) and bool(vowel)
        if shuruk(n):
            out.append("u")  # shuruk, also the conjunction וּ and after a quiescent alef (בָּאוּ)
            continue
        if letter == "ו" and pointed and not after_vowel and n and (_HOLAM in marks or "ֺ" in marks):
            out.append("o")  # holam male
            continue
        if letter == "י" and not vowel and _DAGESH not in marks and n and pointed:
            glide = {"i": "", "e": "i", "a": "i", "o": "i", "u": "i"}.get(prev[-1:], "y")
            ends = n + 1 < len(units) and units[n + 1][0] == "ו" and n + 1 == letters[-1]
            out.append("" if ends and prev.endswith("a") else glide)  # ָיו av
            continue
        if not pointed and letter in "וי" and not first:
            if units[n - 1][0] == letter:
                continue  # doubled וו/יי spells the consonant once
            if n + 1 >= len(units) or units[n + 1][0] != letter:
                out.append("o" if letter == "ו" else "i")
                continue
        if letter == "ה" and final and _DAGESH not in marks and not vowel:
            a = "a" if not pointed else ""  # unpointed: a final he is most often -a
            out.append(a + ("h" if not practical and (a or prev.endswith("a")) else ""))
            continue
        voiced = vowel or shuruk(n + 1)  # a shuruk after a letter is its vowel (רָאוּ ra'u)
        if letter == "א":
            sound = "'" if voiced and not first else ""  # a quiescent alef is not written
        elif letter == "ע":
            sound = "'" if not first and (voiced or not practical) else ""
        elif letter in _GERESH and ("׳" in marks or "'" in marks):
            sound = _GERESH[letter]
        elif letter == "ש":
            sound = "s" if _SIN_DOT in marks else "sh"
        elif letter in _HARD and (_DAGESH in marks or (not pointed and first)):
            sound = _HARD[letter]
        elif letter in "קצץ" and practical:
            sound = "k" if letter == "ק" else "tz"
        else:
            sound = _CONSONANTS[letter]
        if not practical and _DAGESH in marks and forte and letter not in "אהחער":
            sound *= 2  # dagesh forte: a dagesh after a full vowel (gutturals and resh take none)
        if vowel == "e" and _SHVA in marks and not first:
            vowel = ""  # a shva inside the word is silent
        if final and vowel == "a" and _PATAH in marks and letter in "חעה" and prev[-1:] != "a":
            out.append("a" + ("" if practical and letter == "ע" else sound))  # רוּחַ ruakh
            continue
        out.append(sound + vowel)
    return unicodedata.normalize("NFC", "".join(out))


class HebrewTransliterator:
    languages = frozenset({"he"})
    schemes = (
        SchemeInfo(
            SBL,
            "SBL",
            "SBL Handbook general-purpose style in modern pronunciation (boqer tov, shabbat, "
            "ts, q).",
            ("he",),
        ),
        SchemeInfo(
            PRACTICAL,
            "Practical",
            "Israeli everyday romanisation (boker tov, tz, k, no final h).",
            ("he",),
        ),
    )
    default_scheme = SBL
    authority = TranslitAuthority.LLM

    _HINTS: ClassVar[dict[str, str]] = {
        SBL: "the SBL general-purpose style in modern pronunciation (v kh f without dagesh, "
        "q for qof, ts for tsadi, sh, ' for alef and ayin inside a word, a letter with dagesh "
        "forte doubled (rabbah, shabbat), final he after a written as h)",
        PRACTICAL: "everyday Israeli romanisation (v kh f without dagesh, k for qof, tz for "
        "tsadi, ' for alef and ayin only before a vowel inside a word, no doubled letters, no "
        "final h)",
    }

    def prompt_hint(self, scheme: str) -> str:
        return (
            f"Write `translit` in {self._HINTS[scheme]}, keeping each token's punctuation in "
            "Latin form. When `vocalized` is requested, write each token there in Hebrew script "
            "with full niqqud (vowel points and dagesh) as it is read here."
        )

    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool:
        return settings.vowel_restoration == "llm"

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
        out = []
        for n, token in enumerate(tokens):
            form = vocalized[n] if vocalized is not None and n < len(vocalized) else None
            source = form if form and _letters(form) == _letters(token) else token  # same word
            out.append(romanize(source, practical=scheme == PRACTICAL))
        return out

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        def form(text: str) -> str:
            return skeleton(text.casefold().replace("q", "k").replace("tz", "ts"))

        return form(llm) == form(library)


def _letters(text: str) -> str:
    """The consonants of a word, for matching a pointed form to its token: pointed text is
    usually spelled without the vav and yod that unpointed text adds as vowels (בֹּקֶר, בוקר)."""
    plain = unicodedata.normalize("NFD", text)
    return "".join(c for c in plain if unicodedata.category(c) != "Mn" and c not in "וי")

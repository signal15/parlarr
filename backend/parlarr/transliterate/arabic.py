"""Arabic: ALA-LC romanisation and a practical English-friendly scheme, written from the vowel
marks the translation model restores (``transliteration.vowel_restoration``).

Arabic is written without short vowels, so a deterministic reading needs the vocalised form: the
translate call asks the LLM for it (``vocalized``) and the LLM's own line B stays the authority;
this module cross-checks it. CAMeL Tools' diacritiser is not used (it needs multi-gigabyte model
data and the settings contract offers only ``llm`` and ``none``). Without vowel marks the
reading is consonantal, with alif, waw and ya as long vowels.

ALA-LC follows the Library of Congress table in pausal form (no case endings beyond the marks the
LLM wrote; ta marbuta is "ah"), with "al-" for the article without sun-letter assimilation and a
prime between t, d, k or s and a following h (adʹham). The practical scheme drops the diacritics,
writes ' for hamza and ayn, assimilates the article (ash-shams) and writes ta marbuta as "a".
"""

import unicodedata
from collections.abc import Sequence
from typing import ClassVar

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold

ALA_LC, PRACTICAL = "ar.ala_lc", "ar.practical"

_CONSONANTS = {
    "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "ḥ", "خ": "kh", "د": "d", "ذ": "dh", "ر": "r",
    "ز": "z", "س": "s", "ش": "sh", "ص": "ṣ", "ض": "ḍ", "ط": "ṭ", "ظ": "ẓ", "ع": "ʻ", "غ": "gh",
    "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "ء": "ʼ", "أ": "ʼ",
    "إ": "ʼ", "ؤ": "ʼ", "ئ": "ʼ", "پ": "p", "چ": "ch", "ڤ": "v", "گ": "g", "ی": "y", "ک": "k",
}  # fmt: skip
_SHORT = {"َ": "a", "ُ": "u", "ِ": "i"}  # fatha, damma, kasra
_TANWIN = {"ً": "an", "ٌ": "un", "ٍ": "in"}
_SHADDA, _SUKUN, _DAGGER_ALIF = "ّ", "ْ", "ٰ"
_SUN = frozenset("تثدذرزسشصضطظلن")
_HAMZA = frozenset("ءأإؤئ")
_PRIME_BEFORE_H = frozenset("tdks")
_PUNCT = str.maketrans({"؟": "?", "،": ",", "؛": ";", "٪": "%", "ـ": "", **{
    chr(0x0660 + n): str(n) for n in range(10)}})  # fmt: skip
_ALIFS = str.maketrans(dict.fromkeys("أإآٱ", "ا"))
_PREFIXES = {"و": "wa", "ف": "fa", "ب": "bi", "ك": "ka"}  # before the article: wa-al-, bi-al-


def _units(token: str) -> list[tuple[str, frozenset[str]]]:
    """Letters with the marks written on them (harakat, shadda, sukun, dagger alif)."""
    units: list[tuple[str, set[str]]] = []
    for char in unicodedata.normalize("NFC", token.translate(_PUNCT)).replace("ٱ", "ا"):
        if unicodedata.category(char) == "Mn":
            if units:
                units[-1][1].add(char)
        else:
            units.append((char, set()))
    return [(letter, frozenset(marks)) for letter, marks in units]


def _vowel(marks: frozenset[str]) -> str:
    vowel = next((_SHORT[m] for m in marks if m in _SHORT), "")
    vowel += next((_TANWIN[m] for m in marks if m in _TANWIN), "")
    return vowel + ("ā" if _DAGGER_ALIF in marks else "")


def _article(units: list[tuple[str, frozenset[str]]]) -> int:
    """Letters taken by a leading article (ال, or وَال/بِال/فَال/كَال when vowelled), else 0."""
    letters = "".join(letter for letter, _ in units)
    if len(units) > 2 and letters.startswith("ال") and not units[0][1] - {"َ"}:
        return 2
    if (
        len(units) > 4
        and units[0][0] in _PREFIXES
        and units[0][1] & set(_SHORT)
        and letters[1:3] == "ال"
        and not units[1][1]
        and (_SUKUN in units[2][1] or _SHADDA in units[3][1])
    ):
        return 3  # the vowelled prefix tells it from a word such as والد (wālid)
    return 0


def romanize(token: str, *, practical: bool = False) -> str:
    """One token, vocalised or not, in ALA-LC or the practical scheme."""
    units = _units(token)
    vocalised = any(marks for _, marks in units)
    if "".join(letter for letter, _ in units) in ("الله", "ﷲ"):
        return "Allah" if practical else "Allāh"
    out: list[str] = []
    skip = _article(units)
    if skip:
        prefix = f"{_PREFIXES[units[0][0]]}-" if skip == 3 else ""
        sun = units[skip][0] in _SUN
        article = f"a{_CONSONANTS[units[skip][0]]}-" if practical and sun else "al-"
        out.append(prefix + article)
    for n, (letter, marks) in enumerate(units[skip:], start=skip):
        prev = out[-1] if out else ""
        prev_letter, prev_marks = units[n - 1] if n else ("", frozenset())
        after_tanwin = bool(prev_marks & set(_TANWIN))
        if letter == "ا":
            if after_tanwin:
                continue  # the alif carrying tanwin fatha (جدًّا jiddan)
            if not out:
                out.append(_vowel(marks) or "a")
            elif prev.endswith("a"):
                out[-1] = prev[:-1] + "ā"
            else:
                out.append("ā")
        elif letter == "آ":
            out.append("ā" if not out else "ʼā")
        elif letter == "ى":
            if not after_tanwin:
                out[-1:] = [prev[:-1] + "á"] if prev.endswith("a") else [prev, "á"]
        elif letter == "ة":
            ending = "" if prev.endswith("a") else "a"
            out.append(ending if practical else ending + "h")
        elif letter in "وي" and not marks and n:
            short, long, glide = ("u", "ū", "w") if letter == "و" else ("i", "ī", "y")
            if prev.endswith(short):
                out[-1] = prev[:-1] + long
            elif vocalised or prev_letter in "اوي" or prev[-1:] in ("a", "ā", "i", "ī", "u", "ū"):
                out.append(glide)
            else:
                out.append(long)  # unvocalised: the letter most often spells the long vowel
        elif letter in _CONSONANTS or letter in "وي":
            sound = _CONSONANTS.get(letter, "w" if letter == "و" else "y")
            if letter in _HAMZA and not out:  # word-initial hamza is not written
                sound = "" if vocalised else {"أ": "a", "إ": "i"}.get(letter, "")
            if _SHADDA in marks and not (skip and n == skip and letter in _SUN):
                sound *= 2  # the assimilated sun letter after the article is not doubled
            if sound == "h" and not practical and prev in _PRIME_BEFORE_H:
                sound = "ʹh"
            out.append(sound + _vowel(marks))
        else:
            out.append(letter)
    text = "".join(out)
    if practical:
        text = "".join(
            c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn"
        )
        text = text.replace("ʻ", "'").replace("ʼ", "'").replace("ʹ", "")
    return unicodedata.normalize("NFC", text)


def skeleton(text: str) -> str:
    """Consonants only, doubled letters once, without a final h (ta marbuta or a final he may be
    written either way): how a Semitic romanisation is compared when the vowels (the LLM's own
    reading) or the scheme's spelling of them may differ."""
    letters = [c for c in fold(text) if c.isascii() and c not in "aeiouwy"]
    return "".join(c for n, c in enumerate(letters) if not n or c != letters[n - 1]).removesuffix(
        "h"
    )


class ArabicTransliterator:
    languages = frozenset({"ar"})
    schemes = (
        SchemeInfo(
            ALA_LC,
            "ALA-LC",
            "Library of Congress romanisation with macrons and dots (ṣabāḥ al-khayr).",
            ("ar",),
        ),
        SchemeInfo(
            PRACTICAL,
            "Practical",
            "Plain Latin letters for learners, sun letters assimilated (sabah al-khayr).",
            ("ar",),
        ),
    )
    default_scheme = ALA_LC
    authority = TranslitAuthority.LLM

    _HINTS: ClassVar[dict[str, str]] = {
        ALA_LC: "ALA-LC romanisation (ā ī ū for long vowels; ḥ ṣ ḍ ṭ ẓ; ʼ for hamza and ʻ for "
        "ayn; al- for the article without assimilation; ta marbuta as ah)",
        PRACTICAL: "a practical romanisation without diacritics (sh kh gh th dh; ' for hamza and "
        "ayn; the article assimilated before sun letters, as in ash-shams; ta marbuta as a)",
    }

    def prompt_hint(self, scheme: str) -> str:
        return (
            f"Write `translit` in {self._HINTS[scheme]}, keeping each token's punctuation in "
            "Latin form. When `vocalized` is requested, write each token there in Arabic script "
            "with the full harakat it is read with here (fatha, damma, kasra, sukun, shadda, "
            "tanwin)."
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
            # The vocalised form is used only when it spells the same letters.
            source = form if form and _letters(form) == _letters(token) else token
            out.append(romanize(source, practical=scheme == PRACTICAL))
        return out

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return skeleton(llm) == skeleton(library)


def _letters(text: str) -> str:
    """The letters of a word without marks, the hamza seats of alif folded (the vocalised form
    may add a hamza the token leaves out: انا, أَنَا)."""
    plain = unicodedata.normalize("NFD", text)
    return "".join(c for c in plain if unicodedata.category(c) != "Mn").translate(_ALIFS)

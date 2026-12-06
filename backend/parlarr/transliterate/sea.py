"""Lao, Khmer and Burmese: the national romanisations, written syllable by syllable from the
spelling. The LLM's line B is the authority (vowel quality and tone depend on readings the
spelling does not always show); these writers cross-check it and give the settings preview a
reading without a model call. No library meets the dependency policy for these scripts.

- Lao, BGN/PCGN 1966 (the French-based official system): x for ຊ, gn for ຍ, ou for u, é è ô for
  the e, ae and o vowels (Viangchan, Louangphabang, Savannakhét). It shares the Thai syllable
  writer (``thai.syllables``): the two scripts are laid out alike.
- Khmer, UNGEGN (1972): each vowel sign reads by the series of its consonant (a-series kâ, ka;
  o-series kô, kéa), subscripts form clusters (Phnum Pénh), ំ ះ ់ ័ and the series shifters
  ៉ ៊ are applied, and a consonant before a coeng closes the syllable (Kândal).
- Burmese, MLCTS: medials y r w and a leading h, finals closed by asat or stacked (kinzi as ng),
  tones as MLCTS writes them: "." creaky (the bare consonant ka., ိ ု), ":" high (း, ဲ, ော),
  none for low tone and checked syllables (mranma, mangga.la, kye:ju:tangpatai).
"""

import re
import unicodedata
from collections.abc import Sequence
from typing import ClassVar

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.arabic import skeleton
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold
from parlarr.transliterate.thai import Orthography, pairs, read_tokens, syllables

LAO, KHMER, BURMESE = "lo.bgn_pcgn", "km.ungegn", "my.mlcts"

# --- Lao ---------------------------------------------------------------------------------------

_LAO_VOWELS = {
    ("ເ", "ັຍ"): ("ia", 0), ("ເ", "ຍ"): ("ia", 0), ("ເ", "ືອ"): ("ua", 1), ("ເ", "ົາ"): ("ao", 0),
    ("ເ", "າະ"): ("o", 0), ("ເ", "ິ"): ("eu", 1), ("ເ", "ີ"): ("eu", 1), ("ເ", "ະ"): ("é", 0),
    ("ເ", "ັ"): ("é", 1), ("ເ", ""): ("é", 1), ("ແ", "ະ"): ("è", 0), ("ແ", "ັ"): ("è", 1),
    ("ແ", ""): ("è", 1), ("ໂ", "ະ"): ("ô", 0), ("ໂ", ""): ("ô", 1), ("ໄ", ""): ("ai", 0),
    ("ໃ", ""): ("ai", 0), ("", "ົວ"): ("oua", 1), ("", "ັວ"): ("oua", 0), ("", "ວຍ"): ("ouay", 0),
    ("", "ວ"): ("oua", 2), ("", "ົ"): ("ô", 1), ("", "ໍ"): ("o", 0), ("", "ອ"): ("o", 1),
    ("", "ຽ"): ("ia", 1), ("", "ະ"): ("a", 0), ("", "ັ"): ("a", 1), ("", "າ"): ("a", 1),
    ("", "ຳ"): ("am", 0), ("", "ິ"): ("i", 1), ("", "ີ"): ("i", 1), ("", "ຶ"): ("u", 1),
    ("", "ື"): ("u", 1), ("", "ຸ"): ("ou", 1), ("", "ູ"): ("ou", 1),
}  # fmt: skip
_LAO_INITIALS = pairs(
    "ກ=k ຂ=kh ຄ=kh ງ=ng ຈ=ch ສ=s ຊ=x ຍ=gn ດ=d ຕ=t ຖ=th ທ=th ນ=n ບ=b ປ=p ຜ=ph ຝ=f ພ=ph ຟ=f "
    "ມ=m ຢ=y ຣ=r ລ=l ວ=v ຫ=h ອ= ຮ=h ຼ=l"
)
LAO_ORTHOGRAPHY = Orthography(
    initials=_LAO_INITIALS,
    finals=pairs("ກ=k ງ=ng ດ=t ນ=n ບ=p ມ=m ຍ=y ວ=o"),
    clusters={c + "ວ": _LAO_INITIALS[c] + "ou" for c in "ກຂຄງ"},  # ຂວາງ khouang
    vowels=_LAO_VOWELS,
    leads="ເແໂໄໃ",
    signs="ະັາຳິີຶືຸູົໍຽ",
    silent_h="ຫ",
    sonorants="ງຍນມລວຣຼ",
    o_letter="ອ",
    w_letter="ວ",
)
_LAO_CLEAN = str.maketrans(
    {"ໜ": "ຫນ", "ໝ": "ຫມ", "ຯ": ".", **dict.fromkeys(map(chr, range(0x0EC8, 0x0ECC)), None)}
    | {chr(0x0ED0 + n): str(n) for n in range(10)}
)


def romanize_lao(token: str) -> str:
    # Sara am typed as niggahita + sara aa: NFC does not compose it.
    text = token.translate(_LAO_CLEAN).replace("\u0ecd\u0eb2", "\u0eb3")
    words: list[str] = []
    last = ""
    for part in re.split("(ໆ)", text):
        if part == "ໆ":
            # Lao is written without spaces between words, so the mark repeats the syllable
            # before it (ຂອບໃຈຫຼາຍໆ khopchailay lay). ponytail: a two-syllable word before ໆ
            # reads short; the LLM's line B is the authority and a mismatch is only flagged.
            words.append(last)
        elif part:
            read = syllables(part, LAO_ORTHOGRAPHY)
            words.append("".join(read))
            last = read[-1] if read else ""
    return " ".join(words)


# --- Khmer -------------------------------------------------------------------------------------

_KM_CONSONANTS = {
    "ក": ("k", 1), "ខ": ("kh", 1), "គ": ("k", 2), "ឃ": ("kh", 2), "ង": ("ng", 2), "ច": ("ch", 1),
    "ឆ": ("chh", 1), "ជ": ("ch", 2), "ឈ": ("chh", 2), "ញ": ("nh", 2), "ដ": ("d", 1),
    "ឋ": ("th", 1), "ឌ": ("d", 2), "ឍ": ("th", 2), "ណ": ("n", 1), "ត": ("t", 1), "ថ": ("th", 1),
    "ទ": ("t", 2), "ធ": ("th", 2), "ន": ("n", 2), "ប": ("b", 1), "ផ": ("ph", 1), "ព": ("p", 2),
    "ភ": ("ph", 2), "ម": ("m", 2), "យ": ("y", 2), "រ": ("r", 2), "ល": ("l", 2), "វ": ("v", 2),
    "ឝ": ("s", 1), "ឞ": ("s", 1), "ស": ("s", 1), "ហ": ("h", 1), "ឡ": ("l", 1), "អ": ("", 1),
}  # fmt: skip
_KM_SONORANTS = frozenset("ងញនមយរលវ")
# Dependent vowels: (a-series, o-series); "" is the inherent vowel.
_KM_VOWELS = {
    "": ("â", "ô"), "ា": ("a", "éa"), "ិ": ("ĕ", "ĭ"), "ី": ("ei", "i"), "ឹ": ("œ̆", "œ̆"),
    "ឺ": ("œ", "œ"), "ុ": ("ŏ", "ŭ"), "ូ": ("o", "u"), "ួ": ("uŏ", "uŏ"), "ើ": ("aeu", "eu"),
    "ឿ": ("œă", "œă"), "ៀ": ("iĕ", "iĕ"), "េ": ("é", "é"), "ែ": ("ê", "ê"), "ៃ": ("ai", "ey"),
    "ោ": ("aô", "ou"), "ៅ": ("au", "ŏu"),
}  # fmt: skip
# A vowel with nikahit (ំ), reahmuk (ះ) or bantoc / samyok sannya (់ ័) reads differently.
_KM_NIKAHIT = {"": ("âm", "um"), "ុ": ("om", "um"), "ា": ("ăm", "ŏâm"), "ិ": ("ĕm", "ĭm")}
_KM_REAHMUK = {
    "": ("ăh", "eăh"), "ា": ("ăh", "eăh"), "ុ": ("ŏh", "ŭh"), "េ": ("éh", "éh"), "ោ": ("aôh", "uŏh"),
    "ិ": ("ĕh", "ĭh"),
}  # fmt: skip
_KM_SHORT = {"": ("ă", "ŏ"), "ា": ("ă", "oă")}
_KM_INDEPENDENT = {
    "ឥ": "ĕ", "ឦ": "ei", "ឧ": "ŏ", "ឩ": "ŭ", "ឪ": "ŏu", "ឫ": "rœ̆", "ឬ": "rœ", "ឭ": "lœ̆", "ឮ": "lœ",
    "ឯ": "é", "ឰ": "ai", "ឱ": "ao", "ឲ": "ao", "ឳ": "au",
}  # fmt: skip
_COENG, _NIKAHIT, _REAHMUK, _BANTOC, _SAMYOK = "្", "ំ", "ះ", "់", "័"
_TO_A, _TO_O, _SILENT = "៉", "៊", "៍"
_KM_PUNCT = str.maketrans({"។": ".", "៕": ".", "៖": ":", **{chr(0x17E0 + n): str(n) for n in
                                                            range(10)}})  # fmt: skip


def romanize_khmer(token: str) -> str:
    text = unicodedata.normalize("NFC", token.translate(_KM_PUNCT))
    text = re.sub(f"[ក-អ][ិុ]?{_SILENT}", "", text)  # silent letters
    out: list[str] = []
    i, n = 0, len(text)

    def at(j: int) -> str:
        return text[j] if j < n else ""

    def starts_vowel(j: int) -> bool:  # text[j] is followed by a vowel sign of its own
        k = j + 1
        while at(k) in (_TO_A, _TO_O) or at(k) == _COENG:
            k += 2 if at(k) == _COENG else 1
        return bool(at(k)) and ("ា" <= at(k) <= "ៅ" or at(k) in (_NIKAHIT, _REAHMUK))

    while i < n:
        c = at(i)
        if c in _KM_INDEPENDENT:
            out.append(_KM_INDEPENDENT[c])
            i += 1
            continue
        if c not in _KM_CONSONANTS:
            out.append(c)
            i += 1
            continue
        onset, series = _KM_CONSONANTS[c]
        i += 1
        while at(i) == _COENG and at(i + 1) in _KM_CONSONANTS:
            sub, sub_series = _KM_CONSONANTS[at(i + 1)]
            if series == 1 and sub_series == 2 and at(i + 1) not in _KM_SONORANTS:
                series = 2
            onset, i = onset + sub, i + 2
        while at(i) in (_TO_A, _TO_O):
            if at(i) == _TO_A and c == "ប":
                onset = "p" + onset[1:]  # ប៉ is the p sound
            series, i = (1 if at(i) == _TO_A else 2), i + 1
        sign = at(i) if "ា" <= at(i) <= "ៅ" else ""
        i += bool(sign)
        s = series - 1
        closed = at(i) in (_NIKAHIT, _REAHMUK)  # the nasal or h ends the syllable
        if at(i) == _NIKAHIT and sign in _KM_NIKAHIT:
            vowel, i = _KM_NIKAHIT[sign][s], i + 1
        elif at(i) == _REAHMUK and sign in _KM_REAHMUK:
            vowel, i = _KM_REAHMUK[sign][s], i + 1
        elif at(i) == _SAMYOK:
            vowel, i = ("ă", "oă")[s], i + 1
        else:
            vowel = _KM_VOWELS[sign][s]
        coda = ""
        final = at(i)
        if (
            not closed
            and final in _KM_CONSONANTS
            and not starts_vowel(i)
            and at(i + 1) not in (_TO_A, _TO_O)
        ):
            coda = _KM_CONSONANTS[final][0] or ""
            i += 1
            if at(i) == _BANTOC:
                vowel = _KM_SHORT.get(sign, (vowel, vowel))[s]
                i += 1
            if at(i) == _COENG:
                i += 1  # the subscript begins the next syllable (កណ្ដាល Kândal)
        out.append(onset + vowel + coda)
    return unicodedata.normalize("NFC", "".join(out))


# --- Burmese -----------------------------------------------------------------------------------

_MY_CONSONANTS = pairs(
    "က=k ခ=hk ဂ=g ဃ=gh င=ng စ=c ဆ=hc ဇ=j ဈ=jh ဉ=ny ည=ny ဋ=t ဌ=ht ဍ=d ဎ=dh ဏ=n တ=t ထ=ht ဒ=d "
    "ဓ=dh န=n ပ=p ဖ=hp ဗ=b ဘ=bh မ=m ယ=y ရ=r လ=l ဝ=w သ=s ဟ=h ဠ=l အ= ဿ=ss"
)
_MY_FINALS = pairs(
    "က=k ဂ=k င=ng စ=c ဇ=c ည=ny ဉ=ny ဋ=t ဍ=t ဏ=n တ=t ဒ=t ဓ=t န=n ပ=p ဗ=p ဘ=p မ=m ယ=i လ=l ဝ=w သ=t ဟ=h"
)
_MY_STOPS = frozenset("kcpt")
_MY_INDEPENDENT = {"ဣ": "i.", "ဤ": "i", "ဥ": "u.", "ဦ": "u", "ဧ": "e", "ဩ": "au:", "ဪ": "au"}
_MY_MEDIALS = {"ျ": "y", "ြ": "r", "ွ": "w"}
_MY_SIGNS = frozenset("ါာိီုူေဲ")
_ASAT, _STACK, _MY_H, _ANUSVARA, _CREAKY, _HIGH = "်", "္", "ှ", "ံ", "့", "း"
_MY_PUNCT = str.maketrans({"၊": ",", "။": ".", **{chr(0x1040 + n): str(n) for n in range(10)}})


def _my_vowel(signs: set[str]) -> str:
    if "ေ" in signs and signs & {"ာ", "ါ"}:
        return "au"
    if "ိ" in signs and "ု" in signs:
        return "ui"
    for chars, value in (("ေ", "e"), ("ိီ", "i"), ("ုူ", "u"), ("ာါ", "a"), ("ဲ", "ai")):
        if signs & set(chars):
            return value
    return "a"


def romanize_burmese(token: str) -> str:
    text = unicodedata.normalize("NFC", token.translate(_MY_PUNCT))
    out: list[str] = []
    i, n = 0, len(text)

    def at(j: int) -> str:
        return text[j] if j < n else ""

    def asat_follows(j: int) -> bool:  # text[j] is a final: asat (maybe after a tone) follows
        return at(j + 1) == _ASAT or (at(j + 1) in (_CREAKY, _HIGH) and at(j + 2) == _ASAT)

    while i < n:
        c = at(i)
        if c in _MY_INDEPENDENT:
            out.append(_MY_INDEPENDENT[c])
            i += 1
            continue
        if c not in _MY_CONSONANTS:
            out.append(c)
            i += 1
            continue
        onset, i = _MY_CONSONANTS[c], i + 1
        medials, h = "", ""
        while at(i) in _MY_MEDIALS or at(i) == _MY_H:
            if at(i) == _MY_H:
                h = "h"
            else:
                medials += _MY_MEDIALS[at(i)]
            i += 1
        signs: set[str] = set()
        while at(i) in _MY_SIGNS:
            signs.add(at(i))
            i += 1
        vowel, coda, tone, vowel_asat = _my_vowel(signs), "", "", False
        if at(i) == _ANUSVARA:
            coda, i = "m", i + 1
        if at(i) in _MY_FINALS and (asat_follows(i) or at(i + 1) == _STACK):
            coda, i = _MY_FINALS[at(i)], i + 1
        while at(i) in (_ASAT, _CREAKY, _HIGH, _STACK):
            if at(i) == _ASAT and not coda:
                vowel_asat = True  # ော် au: asat on the vowel marks the low tone
            elif at(i) in (_CREAKY, _HIGH):
                tone = "." if at(i) == _CREAKY else ":"
            i += 1
        if coda in _MY_STOPS:
            tone = ""  # checked syllables carry no tone mark
        elif not tone and not vowel_asat and not coda:
            if (vowel == "a" and not signs) or (signs & {"ိ", "ု"} and vowel in ("i", "u")):
                tone = "."  # creaky: the bare consonant, short i and u
            elif vowel in ("ai", "au"):
                tone = ":"
        out.append(h + onset + medials + vowel + coda + tone)
    return "".join(out)


# --- adapters ----------------------------------------------------------------------------------


_WRITERS = {LAO: romanize_lao, KHMER: romanize_khmer, BURMESE: romanize_burmese}


class _Sea:
    """One language and its national scheme; the LLM's line B is the authority."""

    authority = TranslitAuthority.LLM
    default_scheme: ClassVar[str]
    hint: ClassVar[str]

    def prompt_hint(self, scheme: str) -> str:
        return (
            f"Write `translit` in {self.hint}, the syllables of a token written together, "
            "keeping each token's punctuation in Latin form."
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
        # ໆ is Lao's repetition mark; Khmer and Burmese tokens never consist of it.
        return read_tokens(tokens, _WRITERS[self.default_scheme], "ໆ")

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return fold(llm) == fold(library)


class LaoTransliterator(_Sea):
    languages = frozenset({"lo"})
    schemes = (
        SchemeInfo(
            LAO,
            "BGN/PCGN",
            "The 1966 BGN/PCGN system based on Lao official usage (Viangchan, Louangphabang).",
            ("lo",),
        ),
    )
    default_scheme = LAO
    hint = "the BGN/PCGN 1966 romanisation of Lao (x for ຊ, gn for ຍ, ou for u, é è ô, no tones)"


class KhmerTransliterator(_Sea):
    languages = frozenset({"km"})
    schemes = (
        SchemeInfo(
            KHMER,
            "UNGEGN",
            "The UN-approved 1972 romanisation; vowels follow the consonant series (Phnum Pénh).",
            ("km",),
        ),
    )
    default_scheme = KHMER
    hint = "the UNGEGN romanisation of Khmer (vowels by consonant series: â ô éa ĕ ŏ, chh, nh)"

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        # The series vowels are written in many ways (ea, éa, ia); compare the consonants.
        return skeleton(llm) == skeleton(library)


class BurmeseTransliterator(_Sea):
    languages = frozenset({"my"})
    schemes = (
        SchemeInfo(
            BURMESE,
            "MLCTS",
            "Myanmar Language Commission system with tone marks: . creaky, : high (mranma).",
            ("my",),
        ),
    )
    default_scheme = BURMESE
    hint = (
        "the MLCTS romanisation of Burmese (hk ht hp for aspirates, c for စ, j for ဇ, "
        "medials y r w, a dot for creaky and a colon for high tone)"
    )

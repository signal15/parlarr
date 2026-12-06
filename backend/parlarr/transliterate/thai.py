"""Thai: PyThaiNLP word segmentation and the Royal Thai General System of Transcription (RTGS).

RTGS is written here from the spelling, syllable by syllable: leading vowels, true clusters
(kr, khl, pr...), silent ห before sonorants, silent ร (ทร s, สร s, จริง ching), the implicit a of
an open syllable and o of a closed one (sanuk, khanom, rotfai), RTGS finals (k t p ng n m, ย i,
ว o), with tone marks and letters under thanthakhat dropped. PyThaiNLP's own ``royin`` engine is
not used: it reads สวัสดี as swatdi and ห้องน้ำ as ongnam, and its better engines need PyTorch or
a corpus download. The same syllable writer serves Lao (``sea``), whose script shares the
layout. Known limits: irregular words whose sound is not in the spelling (โทรศัพท์ thorasap)
get the spelling reading; a cue where the LLM reads them differently is flagged for review.
"""

import importlib
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from types import ModuleType

from parlarr.core.config import load_bootstrap
from parlarr.core.errors import Unavailable
from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold

RTGS = "th.rtgs"


@dataclass(frozen=True)
class Orthography:
    """What the syllable writer needs to know about a Thai-type script."""

    initials: Mapping[str, str]
    finals: Mapping[str, str]  # letters that can close a syllable
    clusters: Mapping[str, str]  # two-letter onsets, including silent-letter ones (ทร: s)
    # (leading vowel, letters after the onset) -> (romanised, final: 0 none, 1 optional, 2 needed)
    vowels: Mapping[tuple[str, str], tuple[str, int]]
    leads: str
    signs: str  # vowel signs written after, above or below an onset
    silent_h: str
    sonorants: str  # onsets the silent h may lead
    o_letter: str  # อ: a consonant that also spells the vowel o after an onset
    w_letter: str  # ว: after a consonant either a cluster (before a vowel) or the vowel ua
    open_vowel: str = "a"
    closed_vowel: str = "o"


def pairs(spec: str) -> dict[str, str]:
    return dict(pair.split("=", 1) for pair in spec.split())


_THAI_VOWELS = {
    ("เ", "ีย"): ("ia", 1), ("เ", "ือ"): ("uea", 1), ("เ", "าะ"): ("o", 0), ("เ", "า"): ("ao", 0),
    ("เ", "อะ"): ("oe", 0), ("เ", "อ"): ("oe", 1), ("เ", "ิ"): ("oe", 1), ("เ", "็"): ("e", 1),
    ("เ", "ะ"): ("e", 0), ("เ", "ย"): ("oei", 0), ("เ", ""): ("e", 1), ("แ", "็"): ("ae", 1),
    ("แ", "ะ"): ("ae", 0), ("แ", ""): ("ae", 1), ("โ", "ะ"): ("o", 0), ("โ", ""): ("o", 1),
    ("ไ", "ย"): ("ai", 0), ("ไ", ""): ("ai", 0), ("ใ", ""): ("ai", 0), ("", "ัว"): ("ua", 1),
    ("", "ั"): ("a", 1), ("", "ะ"): ("a", 0), ("", "า"): ("a", 1), ("", "ำ"): ("am", 0),
    ("", "ิ"): ("i", 1), ("", "ี"): ("i", 1), ("", "ึ"): ("ue", 1), ("", "ือ"): ("ue", 1),
    ("", "ื"): ("ue", 1), ("", "ุ"): ("u", 1), ("", "ู"): ("u", 1), ("", "็"): ("o", 1),
    ("", "อ"): ("o", 1), ("", "วย"): ("uai", 0), ("", "ว"): ("ua", 2), ("", "รร"): ("a", 1),
}  # fmt: skip

THAI = Orthography(
    initials=pairs(
        "ก=k ข=kh ฃ=kh ค=kh ฅ=kh ฆ=kh ง=ng จ=ch ฉ=ch ช=ch ซ=s ฌ=ch ญ=y ฎ=d ฏ=t ฐ=th ฑ=th "
        "ฒ=th ณ=n ด=d ต=t ถ=th ท=th ธ=th น=n บ=b ป=p ผ=ph ฝ=f พ=ph ฟ=f ภ=ph ม=m ย=y ร=r ฤ=rue "
        "ล=l ฦ=lue ว=w ศ=s ษ=s ส=s ห=h ฬ=l อ= ฮ=h"
    ),
    finals=pairs(
        "ก=k ข=k ค=k ฆ=k จ=t ช=t ซ=t ฌ=t ฎ=t ฏ=t ฐ=t ฑ=t ฒ=t ด=t ต=t ถ=t ท=t ธ=t ศ=t ษ=t "
        "ส=t บ=p ป=p พ=p ฟ=p ภ=p ง=ng ญ=n ณ=n น=n ร=n ล=n ฬ=n ม=m ย=i ว=o"
    ),
    clusters=pairs(
        "กร=kr กล=kl กว=kw ขร=khr ขล=khl ขว=khw คร=khr คล=khl คว=khw ตร=tr ปร=pr ปล=pl "
        "พร=phr พล=phl ผล=phl บร=br บล=bl ดร=dr ฟร=fr ฟล=fl ทร=s สร=s ศร=s ซร=s จร=ch อย=y"
    ),
    vowels=_THAI_VOWELS,
    leads="เแโใไ",
    signs="ะัาำิีึืุู็ๅ",
    silent_h="ห",
    sonorants="งญนมยรลว",
    o_letter="อ",
    w_letter="ว",
)
_THAI_TONES = re.compile("[่-๋]")
# A letter (two after ทร/ตร) with an optional vowel, silenced by thanthakhat: ศัพท์, จันทร์.
_THAI_SILENT = re.compile("(?:ทร|ตร|[ก-ฮ])[ิุ]?์")
_THAI_PUNCT = str.maketrans({"ฯ": ".", **{chr(0x0E50 + n): str(n) for n in range(10)}})


def romanize_word(word: str, o: Orthography) -> str:
    """One word of a Thai-type script, already free of tone marks and silent letters."""
    return "".join(syllables(word, o))


def syllables(word: str, o: Orthography) -> list[str]:
    """The romanised syllables of one word (and any letter outside the script, as written)."""
    out: list[str] = []
    i, n = 0, len(word)

    def at(j: int) -> str:
        return word[j] if j < n else ""

    def onset_follows(j: int) -> bool:  # word[j] starts a syllable: a vowel is written after it
        return bool(at(j + 1)) and (at(j + 1) in o.signs or at(j + 1) == o.o_letter)

    while i < n:
        lead = word[i] if word[i] in o.leads else ""
        i += bool(lead)
        c, nxt, after = at(i), at(i + 1), at(i + 2)
        if c not in o.initials:
            if c:
                out.append(c)
            i += 1
            continue
        if c in "ฤฦ":  # a vowel letter of its own (ฤดู ruedu)
            out.append(o.initials[c])
            i += 1 + (at(i + 1) == "ๅ")
            continue
        # nxt is "" at the end of the word, and "" is in every str: ไห, โห end in a plain h.
        if c == o.silent_h and nxt and nxt in o.sonorants and (lead or after):
            onset, i = o.initials[nxt], i + 2
        elif c + nxt in o.clusters and (
            (lead and (after or o.vowels.get((lead, ""), ("", 1))[1] == 0))  # ไกล, not แກ້ວ
            or (after and (after in o.signs or after == o.o_letter))
            or (after in o.finals and nxt != o.w_letter)
        ):
            onset, i = o.clusters[c + nxt], i + 2
        else:
            onset, i = o.initials[c], i + 1
        vowel, final = "", 0
        for (lead_, letters), (value, takes) in sorted(
            o.vowels.items(), key=lambda item: -len(item[0][1])
        ):
            if lead_ != lead or not word.startswith(letters, i):
                continue
            end = i + len(letters)
            if letters and letters[-1] in o.initials and onset_follows(end - 1):
                continue  # the consonant begins the next syllable
            if takes == 2 and not (at(end) in o.finals and not onset_follows(end)):
                continue
            vowel, final, i = value, takes, end
            break
        else:  # no written vowel: open a, or o closed by the next letter
            c1, c2 = at(i), at(i + 1)
            closes = c1 in o.finals and not onset_follows(i)
            if closes and c2 in o.finals and not onset_follows(i + 1):
                closes = False  # ขนม kha-nom: the next letter closes the following syllable
            vowel, final = (o.closed_vowel, 1) if closes else (o.open_vowel, 0)
        coda = ""
        if final and at(i) in o.finals and not onset_follows(i):
            coda, i = o.finals[at(i)], i + 1
        elif final == 1 and vowel == "a" and word[i - 2 : i] == "รร":
            coda = "n"  # กรรไกร kan-, ธรรม tham
        out.append(onset + vowel + coda)
    return out


def _repeat(token: str, mark: str) -> list[str]:
    """Words of a token with the repetition mark (เพื่อนๆ: phuean phuean). PyThaiNLP keeps the
    spaced form เพื่อน ๆ as one token; the spaces go with the mark."""
    words: list[str] = []
    for part in re.split(rf"\s*({re.escape(mark)})\s*", token):
        if part == mark:
            words.append(words[-1] if words else "")
        elif part:
            words.append(part)
    return words


def romanize(token: str) -> str:
    # Sara am typed as nikhahit + sara aa (OCR, some keyboards): NFC does not compose it.
    text = _THAI_TONES.sub("", token).replace("\u0e4d\u0e32", "\u0e33")
    text = _THAI_SILENT.sub("", text).translate(_THAI_PUNCT)
    return " ".join(romanize_word(word, THAI) for word in _repeat(text, "ๆ"))


def read_tokens(tokens: Sequence[str], write: Callable[[str], str], mark: str) -> list[str]:
    """Each token's reading, or the token itself where the writer reads nothing. A token that is
    only the repetition mark (PyThaiNLP splits เพื่อนๆ into เพื่อน and ๆ) repeats the last word
    of the token before it."""
    readings: list[str] = []
    for k, token in enumerate(tokens):
        if k and token.strip() == mark:
            reading = write(tokens[k - 1] + mark).rpartition(" ")[2]
        else:
            reading = write(token)
        readings.append(reading or token)
    return readings


@cache
def _tokenizer() -> ModuleType:
    # PyThaiNLP creates its data directory on import: keep it in Parlarr's cache directory, not
    # ~/pythainlp-data (SEC-33). A directory it cannot create makes the import fail.
    os.environ.setdefault("PYTHAINLP_DATA", str(load_bootstrap().cache_dir / "pythainlp"))
    try:
        return importlib.import_module("pythainlp.tokenize")
    except OSError as exc:
        raise Unavailable(f"Thai word segmentation cannot start: {exc}") from exc


class ThaiTransliterator:
    languages = frozenset({"th"})
    schemes = (
        SchemeInfo(
            RTGS,
            "RTGS",
            "Royal Thai General System: the official romanisation, no tones or vowel length "
            "(sawatdi khrap).",
            ("th",),
        ),
    )
    default_scheme = RTGS
    authority = TranslitAuthority.LIBRARY
    requires = ("pythainlp",)

    def prompt_hint(self, scheme: str) -> str:
        return (
            "Write `translit` in the Royal Thai General System of Transcription (RTGS): no tone "
            "marks or vowel length, kh ph th ch for aspirated consonants, k t p ng n m for "
            "finals, the syllables of a token written together (sawatdi, khopkhun)."
        )

    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool:
        return False

    def tokenize(self, text: str) -> list[str]:
        words = _tokenizer().word_tokenize(text, engine="newmm", keep_whitespace=False)
        return [str(word) for word in words if str(word).strip()]

    def transliterate(
        self,
        tokens: Sequence[str],
        *,
        language: str,
        scheme: str,
        vocalized: Sequence[str] | None = None,
    ) -> list[str]:
        return read_tokens(tokens, romanize, "ๆ")

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return fold(llm) == fold(library)

"""Cyrillic: deterministic BGN/PCGN, scientific and ISO 9 transliteration, with the LLM's
stressed forms carried into line B when ``transliteration.stress_marks`` is on.

BGN/PCGN follows each language's current table (Ukrainian: the 2010 national system adopted in
2019; Bulgarian: the 2009 streamlined system; Serbian: Gaj's Latin alphabet; Macedonian: the
official system). The optional BGN/PCGN middle dot (t·s for тс) is not written. Scientific
transliteration follows the Slavist tradition; letters of the Turkic and Iranian alphabets that it
does not cover use their ISO 9 forms.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import ClassVar

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold

LANGUAGES = ("ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn")
_VOWELS = "аеёиоуыэюяіїєәөүұӣӯ"
_STRESS = "\u0301\u0300"  # combining acute and grave: stress marks in the LLM's stressed forms


def _t(spec: str) -> dict[str, str]:
    """``"а=a б=b ь="`` -> mapping (an empty value drops the letter)."""
    return dict(pair.split("=", 1) for pair in spec.split())


@dataclass(frozen=True)
class _Table:
    letters: dict[str, str]
    iotated: dict[str, str] = field(default_factory=dict)  # form at word start / after `after`
    after: str = ""  # letters after which the iotated form is used
    pairs: dict[tuple[str, str], str] = field(default_factory=dict)  # (previous, letter) -> form
    final: dict[tuple[str, str], str] = field(default_factory=dict)  # same, at the word end


_RU_BGN = _t(
    "а=a б=b в=v г=g д=d е=e ё=ë ж=zh з=z и=i й=y к=k л=l м=m н=n о=o п=p р=r с=s т=t у=u "
    "ф=f х=kh ц=ts ч=ch ш=sh щ=shch ъ=ʺ ы=y ь=ʹ э=e ю=yu я=ya"
)
_RU_IOTATED = {"е": "ye", "ё": "yë"}
_RU_AFTER = _VOWELS + "йъь"
_APOSTROPHES = "'’ʼ"
_SERBIAN = _t(
    "а=a б=b в=v г=g д=d ђ=đ е=e ж=ž з=z и=i ј=j к=k л=l љ=lj м=m н=n њ=nj о=o п=p р=r с=s "
    "т=t ћ=ć у=u ф=f х=h ц=c ч=č џ=dž ш=š"
)
_RU_SCI = _t(
    "а=a б=b в=v г=g д=d е=e ё=ë ж=ž з=z и=i й=j к=k л=l м=m н=n о=o п=p р=r с=s т=t у=u "
    "ф=f х=x ц=c ч=č ш=š щ=šč ъ=ʺ ы=y ь=ʹ э=è ю=ju я=ja"
)
_ISO9 = _t(
    "а=a б=b в=v г=g ґ=g\u0300 д=d ѓ=ǵ ђ=đ е=e ё=ë є=ê ж=ž з=z ѕ=ẑ и=i і=ì ї=ï й=j ј=ǰ к=k "
    "л=l љ=l\u0302 м=m н=n њ=n\u0302 о=o п=p р=r с=s т=t ћ=ć ќ=ḱ у=u ў=ŭ ф=f х=h ц=c ч=č "
    "џ=d\u0302 ш=š щ=ŝ ъ=ʺ ы=y ь=ʹ э=è ю=û я=â ә=a\u030b ғ=ġ қ=ķ ң=ṇ ө=ô ұ=u\u0307 ү=ù "
    "һ=ḥ ӣ=ī ӯ=ū ҳ=h\u0326 ҷ=c\u0326 '=ʼ ’=ʼ"
)
# Letters of the Turkic and Iranian alphabets, for the scientific scheme.
_ISO9_EXTRA = {c: _ISO9[c] for c in "әғқңөұүһӣӯҳҷ"}

_BGN: dict[str, _Table] = {
    "ru": _Table(_RU_BGN, _RU_IOTATED, _RU_AFTER),
    "uk": _Table(
        _t(
            "а=a б=b в=v г=h ґ=g д=d е=e є=ie ж=zh з=z и=y і=i ї=i й=i к=k л=l м=m н=n о=o "
            "п=p р=r с=s т=t у=u ф=f х=kh ц=ts ч=ch ш=sh щ=shch ь= ю=iu я=ia"
        )
        | dict.fromkeys(_APOSTROPHES, ""),
        {"є": "ye", "ї": "yi", "й": "y", "ю": "yu", "я": "ya"},
        pairs={("з", "г"): "gh"},
    ),
    "be": _Table(
        _RU_BGN | _t("г=h ґ=g і=i ў=w") | dict.fromkeys(_APOSTROPHES, "ʺ"),
        _RU_IOTATED,
        _RU_AFTER + "ў" + _APOSTROPHES,
    ),
    "bg": _Table(
        _t(
            "а=a б=b в=v г=g д=d е=e ж=zh з=z и=i й=y к=k л=l м=m н=n о=o п=p р=r с=s т=t "
            "у=u ф=f х=h ц=ts ч=ch ш=sh щ=sht ъ=a ь=y ю=yu я=ya"
        ),
        final={("и", "я"): "a"},
    ),
    "sr": _Table(_SERBIAN),
    "mk": _Table(
        _t(
            "а=a б=b в=v г=g д=d ѓ=gj е=e ж=zh з=z ѕ=dz и=i ј=j к=k л=l љ=lj м=m н=n њ=nj "
            "о=o п=p р=r с=s т=t ќ=kj у=u ф=f х=h ц=c ч=ch џ=dzh ш=sh"
        )
    ),
    "kk": _Table(_RU_BGN | _t("ә=ä ғ=gh қ=q ң=ng ө=ö ұ=ū ү=ü һ=h і=ī"), _RU_IOTATED, _RU_AFTER),
    "ky": _Table(_RU_BGN | _t("ң=ng ө=ö ү=ü"), _RU_IOTATED, _RU_AFTER),
    "tg": _Table(_RU_BGN | _t("ё=yo ж=zh ғ=gh ӣ=ī қ=q ӯ=ū ҳ=h ҷ=j"), {"е": "ye"}, _RU_AFTER),
    "mn": _Table(_RU_BGN | _t("е=ye ё=yo ж=j й=i ө=ö ү=ü")),
}
_SCIENTIFIC: dict[str, _Table] = {
    "ru": _Table(_RU_SCI),
    "uk": _Table(_RU_SCI | _t("г=h ґ=g є=je и=y і=i ї=ji") | dict.fromkeys(_APOSTROPHES, "ʺ")),
    "be": _Table(_RU_SCI | _t("г=h ґ=g і=i ў=ŭ") | dict.fromkeys(_APOSTROPHES, "ʺ")),
    "bg": _Table(_RU_SCI | _t("щ=št ъ=ă")),
    "sr": _Table(_SERBIAN),
    "mk": _Table(_RU_SCI | _t("ѓ=ǵ ѕ=dz ј=j љ=lj њ=nj ќ=ḱ џ=dž х=h")),
    **{code: _Table(_RU_SCI | _ISO9_EXTRA) for code in ("kk", "ky", "tg", "mn")},
}
_TABLES: dict[str, dict[str, _Table]] = {
    "cyrillic.bgn_pcgn": _BGN,
    "cyrillic.scientific": _SCIENTIFIC,
    "cyrillic.iso9": dict.fromkeys(LANGUAGES, _Table(_ISO9)),
}


def _base(text: str, start: int, step: int) -> str:
    """The nearest character from ``start`` in direction ``step`` that is not a combining mark
    ("" at either end of the token)."""
    i = start
    while 0 <= i < len(text):
        if not unicodedata.combining(text[i]):
            return text[i]
        i += step
    return ""


def romanize(token: str, table: _Table) -> str:
    out: list[str] = []
    for i, char in enumerate(token):
        low = char.lower()
        value = table.letters.get(low)
        if value is None:
            out.append(char)  # punctuation, digits, Latin letters, stress marks
            continue
        prev, nxt = _base(token, i - 1, -1), _base(token, i + 1, 1)
        initial = not prev.isalpha() and prev not in _APOSTROPHES  # an apostrophe is in-word
        if low in table.iotated and (initial or prev.lower() in table.after):
            value = table.iotated[low]
        value = table.pairs.get((prev.lower(), low), value)
        if not nxt.isalpha():
            value = table.final.get((prev.lower(), low), value)
        if char.isupper() and value:
            whole = nxt.isupper() or prev.isupper()  # a word in capitals stays in capitals
            value = value.upper() if whole else value[0].upper() + value[1:]
        out.append(value)
    return unicodedata.normalize("NFC", "".join(out))


def _unstressed(text: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFD", text) if c not in _STRESS)
    return unicodedata.normalize("NFC", plain).casefold().replace("ё", "е")


class CyrillicTransliterator:
    languages = frozenset(LANGUAGES)
    schemes = (
        SchemeInfo(
            "cyrillic.bgn_pcgn",
            "BGN/PCGN",
            "English-friendly romanisation used by the US and UK geographic boards (zh, kh, ya).",
            LANGUAGES,
        ),
        SchemeInfo(
            "cyrillic.scientific",
            "Scientific",
            "Scholarly transliteration with háčeks (ž, č, š, ja).",
            LANGUAGES,
        ),
        SchemeInfo(
            "cyrillic.iso9",
            "ISO 9",
            "One Latin letter per Cyrillic letter (ž, č, ŝ, û, â); reversible.",
            LANGUAGES,
        ),
    )
    default_scheme = "cyrillic.bgn_pcgn"
    authority = TranslitAuthority.LIBRARY

    _HINTS: ClassVar[dict[str, str]] = {
        "cyrillic.bgn_pcgn": "BGN/PCGN romanisation (Russian: ye and yë at the start of a word "
        "and after vowels, й, ъ and ь; ʹ for ь, ʺ for ъ)",
        "cyrillic.scientific": "scientific transliteration (ž, č, š, šč, ju, ja; ʹ for ь)",
        "cyrillic.iso9": "ISO 9 transliteration (one Latin letter per Cyrillic letter: ž, č, š, "
        "ŝ, û, â)",
    }

    def prompt_hint(self, scheme: str) -> str:
        # The prompt asks for `vocalized` only when stress marks are on (wants_vocalized), so
        # the stress sentence applies exactly then; the generic request says "vowel marks".
        return (
            f"Write `translit` in {self._HINTS[scheme]}, keeping each token's punctuation. "
            "When `vocalized` is requested, write each token there in Cyrillic with a combining "
            "acute accent (U+0301) on the stressed vowel of every word of more than one "
            "syllable (молоко\u0301), and ё where it is pronounced (всё)."
        )

    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool:
        return settings.stress_marks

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
        table = _TABLES[scheme].get(language, _TABLES[scheme]["ru"])
        out = []
        for n, token in enumerate(tokens):
            stressed = vocalized[n] if vocalized is not None and n < len(vocalized) else None
            # The stressed form is used only when it is the same word (it may add ё).
            source = (
                stressed
                if stressed is not None and _unstressed(stressed) == _unstressed(token)
                else token
            )
            out.append(romanize(source, table) or token)
        return out

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return fold(llm) == fold(library)

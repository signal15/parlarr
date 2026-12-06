"""Korean: Revised Romanization following pronunciation.

No maintained library meets the dependency policy (g2pK's last release was in 2020), so the
standard pronunciation rules are applied here on Hangul jamo within each word: liaison,
final-consonant neutralisation, nasalisation, liquidisation, ㄹ nasalisation, palatalisation and
aspiration (including ㅎ deletion), with the predicate stem rules for ㄺ before ㄱ (읽고 ilgo, but
the nouns 닭 흙 칡 keep ㄱ) and 밟- (밟다 bapda).

Known limits: ㄴ insertion in compounds depends on word structure, so it is applied only to the
frequent words in _N_INSERTION (서울역 seoullyeok, 꽃잎 kkonnip); other compounds get the plain
liaison reading. Tensification is not written in Revised Romanization, so it is ignored; so is
the noun exception that keeps h after ㄱ, ㄷ, ㅂ (묵호 Mukho).
"""

import itertools
from collections.abc import Sequence

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.base import SchemeInfo, TranslitAuthority, fold

_FIRST, _LAST = 0xAC00, 0xD7A3
_INITIALS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_FINALS = ("", *"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ")
_VOWELS = [
    "a",
    "ae",
    "ya",
    "yae",
    "eo",
    "e",
    "yeo",
    "ye",
    "o",
    "wa",
    "wae",
    "oe",
    "yo",
    "u",
    "wo",
    "we",
    "wi",
    "yu",
    "eu",
    "ui",
    "i",
]  # ㅏ ... ㅣ in Unicode order
_INITIAL_RR = dict(
    zip(
        _INITIALS,
        [
            "g",
            "kk",
            "n",
            "d",
            "tt",
            "r",
            "m",
            "b",
            "pp",
            "s",
            "ss",
            "_",
            "j",
            "jj",
            "ch",
            "k",
            "t",
            "p",
            "h",
        ],
        strict=True,
    )
) | {"ㅇ": ""}
_FINAL_RR = {"": "", "ㄱ": "k", "ㄴ": "n", "ㄷ": "t", "ㄹ": "l", "ㅁ": "m", "ㅂ": "p", "ㅇ": "ng"}
# The sound a final consonant has before another consonant or at the end of a word.
_NEUTRAL = {
    **dict.fromkeys("ㄱㄲㅋㄳㄺ", "ㄱ"),
    **dict.fromkeys("ㄴㄵㄶ", "ㄴ"),
    **dict.fromkeys("ㄷㅅㅆㅈㅊㅌㅎ", "ㄷ"),
    **dict.fromkeys("ㄹㄼㄽㄾㅀ", "ㄹ"),
    **dict.fromkeys("ㅁㄻ", "ㅁ"),
    **dict.fromkeys("ㅂㅍㅄㄿ", "ㅂ"),
    "ㅇ": "ㅇ",
    "": "",
}
# Double finals: (consonant that stays, consonant that moves on before a vowel).
_SPLIT = {
    "ㄳ": ("ㄱ", "ㅅ"),
    "ㄵ": ("ㄴ", "ㅈ"),
    "ㄶ": ("ㄴ", "ㅎ"),
    "ㄺ": ("ㄹ", "ㄱ"),
    "ㄻ": ("ㄹ", "ㅁ"),
    "ㄼ": ("ㄹ", "ㅂ"),
    "ㄽ": ("ㄹ", "ㅅ"),
    "ㄾ": ("ㄹ", "ㅌ"),
    "ㄿ": ("ㄹ", "ㅍ"),
    "ㅀ": ("ㄹ", "ㅎ"),
    "ㅄ": ("ㅂ", "ㅅ"),
}
_ASPIRATED = {"ㄱ": "ㅋ", "ㄷ": "ㅌ", "ㅈ": "ㅊ", "ㅂ": "ㅍ"}
_NASAL = {"ㄱ": "ㅇ", "ㄷ": "ㄴ", "ㅂ": "ㅁ"}
_I = 20  # medial index of ㅣ
_DALK = frozenset("닭흙칡")  # nouns whose ㄺ keeps ㄱ before ㄱ (닭고기 dakgogi)
# ponytail: a word list, not a ㄴ-insertion rule (which needs morpheme boundaries); extend it
# when a frequent compound reads wrong. Each word maps to its spelling with the inserted ㄴ.
_N_INSERTION = {
    "서울역": "서울녁", "꽃잎": "꽃닢", "나뭇잎": "나뭇닢", "깻잎": "깻닢", "앞일": "앞닐",
    "색연필": "색년필", "한여름": "한녀름", "늦여름": "늦녀름", "십육": "십뉵", "담요": "담뇨",
    "솜이불": "솜니불", "맨입": "맨닙", "물약": "물냑", "볼일": "볼닐", "식용유": "식용뉴",
    "휘발유": "휘발뉴",
}  # fmt: skip


def _apply_rules(syllables: list[list[str | int]], run: str) -> None:
    """Rewrite [initial, medial, final] syllables of ``run`` in place to their pronunciation."""
    for n, (a, b) in enumerate(itertools.pairwise(syllables)):
        final, initial = str(a[2]), str(b[0])
        if initial not in "ㅇㅎ":  # predicate stem rules before a consonant
            if final == "ㄺ" and initial == "ㄱ" and run[n] not in _DALK:
                final = "ㄹ"  # 읽고 -> 일꼬, 맑게 -> 말께
            elif final == "ㄼ" and run[n] == "밟":
                final = "ㅂ"  # 밟다 -> 밥따
        stay, last = _SPLIT.get(final, ("", final))
        if last == "ㅎ" and initial in "ㅇㄱㄷㅈㄴㅅ":
            # ㅎ is silent before a vowel or ㅅ, aspirates ㄱ ㄷ ㅈ and sounds like ㄴ before ㄴ.
            final = stay if initial != "ㄴ" else (stay or "ㄴ")
            initial = _ASPIRATED.get(initial, initial)
            stay, last = _SPLIT.get(final, ("", final))
        if initial == "ㅇ" and last and last != "ㅇ":  # liaison: the final moves on
            final, initial = stay, last
            if initial in "ㄷㅌ" and b[1] == _I:  # palatalisation: 같이 -> 가치
                initial = "ㅈ" if initial == "ㄷ" else "ㅊ"
        elif initial == "ㅎ" and (_ASPIRATED.get(last) or _ASPIRATED.get(_NEUTRAL[last])):
            # aspiration: 축하 -> 추카, 앉히다 -> 안치다
            final, initial = stay, _ASPIRATED.get(last) or _ASPIRATED[_NEUTRAL[last]]
            if initial == "ㅌ" and b[1] == _I:  # 닫히다 -> 다치다
                initial = "ㅊ"
        elif initial != "ㅇ":
            final = _NEUTRAL[final]
            if final == "ㄴ" and initial == "ㄹ":  # liquidisation: 신라 -> 실라
                final = "ㄹ"
            elif final == "ㄹ" and initial == "ㄴ":  # 설날 -> 설랄
                initial = "ㄹ"
            elif initial == "ㄹ" and final and final in "ㅁㅇㄱㄷㅂ":  # 종로 -> 종노, 국립 -> 궁닙
                initial = "ㄴ"
            if final in _NASAL and initial in "ㄴㅁ":  # nasalisation: 합니다 -> 함니다
                final = _NASAL[final]
        a[2], b[0] = final, initial
    if syllables:
        final = str(syllables[-1][2])
        syllables[-1][2] = "ㅂ" if final == "ㄼ" and run[-1] == "밟" else _NEUTRAL[final]


def _romanize_run(run: str) -> str:
    for word, spoken in _N_INSERTION.items():
        run = run.replace(word, spoken)
    syllables: list[list[str | int]] = []
    for char in run:
        code = ord(char) - _FIRST
        syllables.append([_INITIALS[code // 588], code % 588 // 28, _FINALS[code % 28]])
    _apply_rules(syllables, run)
    out = []
    for n, (initial, medial, final) in enumerate(syllables):
        start = _INITIAL_RR[str(initial)]
        if initial == "ㄹ" and n and syllables[n - 1][2] == "ㄹ":
            start = "l"  # ㄹㄹ is ll
        out.append(start + _VOWELS[int(medial)] + _FINAL_RR[_NEUTRAL[str(final)]])
    return "".join(out)


def romanize(token: str) -> str:
    """Revised Romanization of one word; characters other than Hangul syllables are kept."""
    out, run = [], ""
    for char in token:
        if _FIRST <= ord(char) <= _LAST:
            run += char
            continue
        if run:
            out.append(_romanize_run(run))
            run = ""
        out.append(char)
    if run:
        out.append(_romanize_run(run))
    return "".join(out)


class KoreanTransliterator:
    languages = frozenset({"ko"})
    schemes = (
        SchemeInfo(
            "ko.rr",
            "Revised Romanization",
            "South Korea's official romanisation, written as the word is pronounced.",
            ("ko",),
        ),
    )
    default_scheme = "ko.rr"
    authority = TranslitAuthority.LIBRARY

    def prompt_hint(self, scheme: str) -> str:
        return (
            "Write `translit` in Revised Romanization as each word is pronounced (같이 gachi, "
            "감사합니다 gamsahamnida), keeping each token's punctuation."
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
        return [romanize(token) or token for token in tokens]

    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool:
        return fold(llm) == fold(library)

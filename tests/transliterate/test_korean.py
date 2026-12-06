"""Korean Revised Romanization by pronunciation (PR-22 acceptance 2)."""

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry
from parlarr.transliterate.korean import KoreanTransliterator, romanize
from tests.helpers import Golden
from tests.transliterate.test_registry import corpus_golden

ADAPTER = KoreanTransliterator()


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # plain syllables, final-consonant neutralisation
        ("지민", "jimin"), ("밥", "bap"), ("부엌", "bueok"), ("값", "gap"), ("라디오", "radio"),
        ("머리", "meori"), ("희망", "huimang"), ("전화", "jeonhwa"),
        # liaison (double finals split, ㄲ/ㅆ move whole)
        ("역이", "yeogi"), ("먹을래요", "meogeullaeyo"), ("읽어", "ilgeo"), ("닭이", "dalgi"),
        ("없어", "eopseo"), ("있어", "isseo"), ("영어", "yeongeo"),
        # nasalisation
        ("감사합니다", "gamsahamnida"), ("국물", "gungmul"), ("백마", "baengma"),
        ("먹는", "meongneun"),
        # ㄹ after ㅁ ㅇ ㄱ ㄷ ㅂ becomes ㄴ
        ("종로", "jongno"), ("심리", "simni"), ("국립", "gungnip"),
        # liquidisation
        ("신라", "silla"), ("설날", "seollal"),
        # palatalisation
        ("같이", "gachi"), ("굳이", "guji"), ("해돋이", "haedoji"), ("닫히다", "dachida"),
        # aspiration and ㅎ deletion
        ("좋다", "jota"), ("축하", "chuka"), ("앉히다", "anchida"), ("밝히다", "balkida"),
        ("좋아", "joa"), ("않아", "ana"), ("싫어", "sireo"), ("놓는", "nonneun"), ("좋소", "joso"),
        # predicate stems: ㄺ before ㄱ is ㄹ (not in the nouns 닭 흙 칡), 밟- is ㅂ
        ("읽고", "ilgo"), ("맑게", "malge"), ("읽는", "ingneun"), ("읽다", "ikda"),
        ("닭고기", "dakgogi"), ("흙과", "heukgwa"), ("밟다", "bapda"), ("밟는", "bamneun"),
        ("밟아", "balba"), ("밟", "bap"), ("넓다", "neolda"),
        # ㄴ insertion in the listed compounds
        ("서울역", "seoullyeok"), ("서울역에서", "seoullyeogeseo"), ("꽃잎", "kkonnip"),
        ("꽃잎이", "kkonnipi"), ("색연필", "saengnyeonpil"), ("한여름", "hannyeoreum"),
        ("십육", "simnyuk"), ("삼십육", "samsimnyuk"), ("휘발유", "hwiballyu"),
    ],
)  # fmt: skip
def test_rr_follows_pronunciation(word: str, expected: str) -> None:
    assert romanize(word) == expected


def test_punctuation_and_other_scripts_are_kept() -> None:
    assert ADAPTER.transliterate(
        ["안녕하세요,", "KTX", "어디예요?", "2024년"], language="ko", scheme="ko.rr"
    ) == ["annyeonghaseyo,", "KTX", "eodiyeyo?", "2024nyeon"]


def test_adapter_contract() -> None:
    assert ADAPTER.tokenize("정말 감사합니다.") == ["정말", "감사합니다."]
    assert ADAPTER.agrees("Jimin", "jimin", scheme="ko.rr")
    assert not ADAPTER.agrees("gamsahapnida", "gamsahamnida", scheme="ko.rr")
    assert not ADAPTER.wants_vocalized("ko.rr", TransliterationSettings(stress_marks=True))
    assert "Revised Romanization" in ADAPTER.prompt_hint("ko.rr")


def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("ko"), "transliterate/ko.json")


def test_line_b_keeps_the_llm_capital_of_a_name() -> None:
    """Issue #119: library authority, but a name the LLM capitalised and the library agrees with
    keeps the capital (invented line "지민 씨, 서울 가요?")."""
    tokens = ["지민", "씨,", "서울", "가요?"]
    library = ADAPTER.transliterate(tokens, language="ko", scheme="ko.rr")
    assert library == ["jimin", "ssi,", "seoul", "gayo?"]
    chosen, mismatch = registry.choose_line_b(
        tokens, ["Jimin", "ssi,", "Seoul", "kayo?"], library, ADAPTER, "ko.rr"
    )
    # "kayo?" disagrees: the library's entry, the mismatch flag, no capital carried.
    assert (chosen, mismatch) == (["Jimin", "ssi,", "Seoul", "gayo?"], True)

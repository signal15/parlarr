"""Japanese (PR-22 acceptance 4): Hepburn romaji from the token readings, and kana when chosen.
The romaji writer is tested on its own with given readings; the adapter needs the extra."""

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry
from parlarr.transliterate.japanese import (
    JapaneseTransliterator,
    Morpheme,
    romanize,
    to_hiragana,
    to_katakana,
)
from tests.corpus import lines
from tests.helpers import Golden
from tests.transliterate.test_registry import corpus_golden, needs_extra

ADAPTER = JapaneseTransliterator()


def word(*parts: tuple[str, str, str]) -> list[Morpheme]:
    return [Morpheme(surface, reading, pos) for surface, reading, pos in parts]


NOUN, VERB, PARTICLE, AUX, SYMBOL = "名詞", "動詞", "助詞", "助動詞", "補助記号"


@pytest.mark.parametrize(
    ("morphemes", "hepburn", "kunrei"),
    [
        (word(("今日", "キョウ", NOUN)), "kyō", "kyô"),
        (word(("東京", "トウキョウ", NOUN)), "tōkyō", "tôkyô"),
        (word(("お母さん", "オカアサン", NOUN)), "okāsan", "okâsan"),
        (word(("映画", "エイガ", NOUN)), "eiga", "eiga"),  # ei stays
        (word(("思う", "オモウ", VERB)), "omou", "omou"),  # a verb's final う
        (word(("ましょう", "マショウ", AUX)), "mashō", "masyô"),
        (word(("コーヒー", "コーヒー", NOUN)), "kōhī", "kôhî"),
        (word(("学校", "ガッコウ", NOUN)), "gakkō", "gakkô"),
        (word(("抹茶", "マッチャ", NOUN)), "matcha", "mattya"),
        (word(("降っ", "フッ", VERB), ("て", "テ", PARTICLE)), "futte", "hutte"),  # っ across
        (word(("原因", "ゲンイン", NOUN)), "gen'in", "gen'in"),
        (word(("新聞", "シンブン", NOUN)), "shinbun", "sinbun"),
        (word(("は", "ハ", PARTICLE)), "wa", "wa"),
        (word(("へ", "ヘ", PARTICLE)), "e", "e"),
        (word(("を", "ヲ", PARTICLE)), "o", "o"),
        (word(("ちょっと", "チョット", "副詞")), "chotto", "tyotto"),
        (word(("ジュース", "ジュース", NOUN)), "jūsu", "zyûsu"),
        (word(("ティー", "ティー", NOUN)), "tī", "tî"),
        (word(("ファイル", "ファイル", NOUN)), "fairu", "hairu"),
        (word(("ウィキ", "ウィキ", NOUN)), "wiki", "wiki"),
        (word(("ヴァイオリン", "ヴァイオリン", NOUN)), "vaiorin", "vaiorin"),
        (word(("ふじ", "", NOUN)), "", ""),  # no reading: the token is used
        (word(("。", "。", SYMBOL)), ".", "."),
        (word(("Ｔシャツ", "ティーシャツ", NOUN)), "tīshatsu", "tîsyatu"),
        (word(("ABC", "エービーシー", NOUN)), "ABC", "ABC"),
        (word(("あっ", "アッ", "感動詞")), "a", "a"),  # a final っ is not written
        (word(("こんにちは", "コンニチハ", "感動詞")), "konnichiwa", "konnitiwa"),
        (word(("こんばんは", "コンバンハ", "感動詞")), "konbanwa", "konbanwa"),
    ],
)
def test_romaji(morphemes: list[Morpheme], hepburn: str, kunrei: str) -> None:
    surface = "".join(m.surface for m in morphemes)
    expected = hepburn or surface
    assert (romanize(morphemes) or surface) == expected
    assert (romanize(morphemes, kunrei=True) or surface) == (kunrei or surface)


def test_kana_conversion() -> None:
    assert to_hiragana("キョウハ、ヴ") == "きょうは、ゔ"
    assert to_katakana("きょうは、ABC") == "キョウハ、ABC"


def test_agreement() -> None:
    assert ADAPTER.agrees("Kyō", "kyou", scheme="ja.hepburn")
    assert ADAPTER.agrees("shimbun", "shinbun", scheme="ja.hepburn")
    assert ADAPTER.agrees("Tōkyō", "tookyoo", scheme="ja.hepburn")
    assert not ADAPTER.agrees("ashita", "asu", scheme="ja.hepburn")
    assert ADAPTER.agrees("キョウ", "きょう", scheme="ja.hiragana")
    assert not ADAPTER.agrees("あした", "あす", scheme="ja.katakana")
    assert not ADAPTER.agrees("がっこう", "かっこう", scheme="ja.hiragana")  # voicing counts
    assert not ADAPTER.agrees("ばか", "はか", scheme="ja.hiragana")
    assert ADAPTER.agrees("ガッコウ。", "がっこう", scheme="ja.hiragana")
    assert ADAPTER.agrees("ｶﾞｯｺｳ", "がっこう", scheme="ja.katakana")  # half-width


def test_metadata() -> None:
    assert not ADAPTER.wants_vocalized("ja.hepburn", TransliterationSettings(stress_marks=True))
    for scheme in ADAPTER.schemes:
        assert "`translit`" in ADAPTER.prompt_hint(scheme.id)


@needs_extra
def test_corpus_tokens_produce_hepburn_romaji() -> None:
    line = lines("ja")[0]  # 今日は雨が降っています。
    out = ADAPTER.transliterate(line["tokens"], language="ja", scheme="ja.hepburn")
    assert out == ["kyō", "wa", "ame", "ga", "futte", "imasu", "."] == line["translit"]
    kunrei = ADAPTER.transliterate(line["tokens"], language="ja", scheme="ja.kunrei")
    assert kunrei == ["kyô", "wa", "ame", "ga", "hutte", "imasu", "."]


@needs_extra
def test_kana_when_chosen() -> None:
    tokens = ["今日", "は", "雨", "。", "OK"]
    assert ADAPTER.transliterate(tokens, language="ja", scheme="ja.hiragana") == [
        "きょう",
        "は",
        "あめ",
        "。",
        "OK",
    ]
    assert ADAPTER.transliterate(tokens, language="ja", scheme="ja.katakana") == [
        "キョウ",
        "ハ",
        "アメ",
        "。",
        "OK",
    ]


@needs_extra
def test_tokens_are_read_in_context_and_alone_when_split_differently() -> None:
    # Sudachi reads 一緒 as one word; tokens that split it are read alone.
    assert ADAPTER.transliterate(["一", "緒", "に"], language="ja", scheme="ja.hepburn")[2] == "ni"
    assert ADAPTER.transliterate(["待って", "ください"], language="ja", scheme="ja.hepburn") == [
        "matte",
        "kudasai",
    ]
    assert ADAPTER.tokenize("今日は雨。") == ["今日", "は", "雨", "。"]


@needs_extra
@pytest.mark.parametrize(
    ("tokens", "hepburn", "hiragana"),
    [
        (["私", "は"], ["watashi", "wa"], ["わたし", "は"]),
        (["日本", "へ"], ["nihon", "e"], ["にほん", "へ"]),
        (["明日"], ["ashita"], ["あした"]),
        (["言う"], ["iu"], ["いう"]),
        (["何", "を"], ["nani", "o"], ["なに", "を"]),
        (["何", "が"], ["nani", "ga"], ["なに", "が"]),
        (["何", "も"], ["nani", "mo"], ["なに", "も"]),
        (["何", "です", "か"], ["nan", "desu", "ka"], ["なん", "です", "か"]),
        (["こんにちは"], ["konnichiwa"], ["こんにちは"]),  # kana keep the spelling
        (["こんばんは"], ["konbanwa"], ["こんばんは"]),
    ],
)
def test_everyday_readings(tokens: list[str], hepburn: list[str], hiragana: list[str]) -> None:
    assert ADAPTER.transliterate(tokens, language="ja", scheme="ja.hepburn") == hepburn
    assert ADAPTER.transliterate(tokens, language="ja", scheme="ja.hiragana") == hiragana


@needs_extra
def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("ja"), "transliterate/ja.json")


@needs_extra
@pytest.mark.parametrize(("scheme", "rain"), [("ja.hiragana", "あめ"), ("ja.katakana", "アメ")])
def test_kana_scheme_rejects_an_llm_romaji_line(scheme: str, rain: str) -> None:
    """Issue #119: with a kana scheme, an LLM line B entry in romaji gives way to the library's
    kana reading and the cue stays flagged (invented line 明日は雨です。)."""
    tokens = ["明日", "は", "雨", "です。"]
    library = ADAPTER.transliterate(tokens, language="ja", scheme=scheme)
    assert library[2] == rain
    chosen, mismatch = registry.choose_line_b(
        tokens, ["ashita", "wa", rain, "desu."], library, ADAPTER, scheme
    )
    assert chosen == library
    assert mismatch
    # A kana line from the LLM stays (LLM authority): its reading of 明日 wins.
    chosen, _ = registry.choose_line_b(
        tokens, ["あす", "は", "あめ", "です。"], library, ADAPTER, "ja.hiragana"
    )
    assert chosen is not None and chosen[0] == "あす"

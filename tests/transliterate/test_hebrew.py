"""Hebrew (PR-23 acceptance 1): SBL general-purpose and practical romanisation of LLM-pointed
tokens, the reading without niqqud, and the corpus golden."""

import pytest

from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate.hebrew import HebrewTransliterator, romanize
from tests.helpers import Golden
from tests.transliterate.test_registry import corpus_golden

HEBREW = HebrewTransliterator()
# Invented sentence: "Shalom, Yael! The coffee here is excellent."
TOKENS = ["שלום,", "יעל!", "הקפה", "כאן", "מצוין."]
VOCALIZED = ["שָׁלוֹם,", "יָעֵל!", "הַקָּפֶה", "כָּאן", "מְצוּיָּן."]


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [
        ("he.sbl", ["shalom,", "ya'el!", "haqqafe", "kan", "metsuyyan."]),  # dagesh forte
        ("he.practical", ["shalom,", "ya'el!", "hakafe", "kan", "metzuyan."]),
    ],
)
def test_pointed_sentence_per_scheme(scheme: str, expected: list[str]) -> None:
    assert HEBREW.transliterate(TOKENS, language="he", scheme=scheme, vocalized=VOCALIZED) == (
        expected
    )


@pytest.mark.parametrize(
    ("word", "sbl", "practical"),
    [
        ("בֹּקֶר", "boqer", "boker"),  # holam, dagesh lene, segol
        ("טוֹב", "tov", "tov"),  # holam male, spirant bet
        ("רוּחַ", "ruakh", "ruakh"),  # shuruk, patah furtivum
        ("שׁוֹמֵעַ", "shomea'", "shomea"),  # furtive patah under ayin
        ("שָׁמַע", "shama'", "shama"),  # final ayin without a vowel
        ("יִשְׂרָאֵל", "yisra'el", "yisra'el"),  # sin dot, silent shva, alef between vowels
        ("רֹאשׁ", "rosh", "rosh"),  # quiescent alef
        ("עָלָיו", "alav", "alav"),  # -av ending
        ("וּבַיִת", "uvayit", "uvayit"),  # conjunction u-
        ("תּוֹרָה", "torah", "tora"),  # final he after a
        ("אֵיפֹה", "eifo", "eifo"),  # tsere + yod, final he after o
        ("ג׳ִירָפָה", "jirafah", "jirafa"),  # geresh
        ("צָהֳרַיִם", "tsahorayim", "tzahorayim"),  # hataf qamats
        ("מְאֹד", "me'od", "me'od"),  # vocal shva at the start
        ("פִּתְאֹם", "pit'om", "pit'om"),
        ("בֵּית־סֵפֶר", "beit-sefer", "beit-sefer"),  # maqaf
        # Issue #119: SBL doubles a letter with dagesh forte (a dagesh after a vowel)
        ("רַבָּה", "rabbah", "raba"),
        ("שַׁבָּת", "shabbat", "shabat"),
        ("הַשָּׁנָה", "hashshanah", "hashana"),  # a digraph doubles whole
        ("סֻכּוֹת", "sukkot", "sukot"),
        ("אִמָּא", "imma", "ima"),
        ("חַוָּה", "khavvah", "khava"),  # vav with dagesh after a vowel is a doubled v
        ("הָרִאשׁוֹן", "harishon", "harishon"),  # resh takes no dagesh
        ("הוּא", "hu", "hu"),  # a shuruk alone makes the word pointed
        # Review round 1: no doubling after a shva or on the last letter; shuruk after alef
        ("שְׁתַּיִם", "shetayim", "shetayim"),  # dagesh after a vocal shva is lene
        ("לְבָּן", "leban", "leban"),
        ("אַתְּ", "at", "at"),  # word-final dagesh
        ("בָּאוּ", "ba'u", "ba'u"),  # shuruk after a quiescent alef, which carries it
        ("רָאוּ", "ra'u", "ra'u"),
        ("צִוָּה", "tsivvah", "tziva"),  # vav with dagesh and a vowel is a doubled v
        ("צִוּוּ", "tsivvu", "tzivu"),  # doubled vav: consonant v with dagesh forte, then shuruk
        ("כִּוּוּן", "kivvun", "kivun"),
    ],
)
def test_word_table(word: str, sbl: str, practical: str) -> None:
    assert romanize(word) == sbl
    assert romanize(word, practical=True) == practical


def test_long_run_of_shuruk_shaped_vavs_returns() -> None:
    """Review round 4: a run of vav-with-dagesh units must not recurse once per unit."""
    word = "צִ" + "וּ" * 5000
    assert romanize(word).startswith("ts")
    assert HEBREW.transliterate(["צ"], language="he", scheme="he.sbl", vocalized=[word])


def test_unpointed_tokens_read_vav_and_yod_as_vowels() -> None:
    """vowel_restoration "none": consonants, with vav and yod between consonants as o and i."""
    assert HEBREW.transliterate(["טוב", "דני", "תחנה", "בוקר"], language="he", scheme="he.sbl") == [
        "tov",
        "dni",
        "tkhnah",
        "boqr",
    ]
    assert romanize("תקווה") == "tqvah"  # doubled vav is the consonant


def test_vowels_are_requested_only_with_llm_restoration() -> None:
    assert HEBREW.wants_vocalized("he.sbl", TransliterationSettings())
    assert not HEBREW.wants_vocalized("he.sbl", TransliterationSettings(vowel_restoration="none"))
    assert "niqqud" in HEBREW.prompt_hint("he.practical")
    assert HEBREW.tokenize("בוקר טוב") == ["בוקר", "טוב"]


def test_agrees_compares_consonants() -> None:
    assert HEBREW.agrees("Dani.", "dani.", scheme="he.sbl")
    assert HEBREW.agrees("hatakhana?", "hatakhanah?", scheme="he.sbl")  # final h either way
    assert HEBREW.agrees("boker", "boqer", scheme="he.practical")
    assert not HEBREW.agrees("lekhem", "melekh", scheme="he.sbl")


def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("he"), "transliterate/he.json")

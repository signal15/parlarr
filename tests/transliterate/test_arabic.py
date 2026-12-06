"""Arabic (PR-23 acceptance 1 and 3): ALA-LC and practical romanisation of LLM-vocalised tokens,
the consonantal reading without vowels, and the corpus golden."""

import pytest

from parlarr.core.models import Cue, LitPair
from parlarr.pipeline.stages.transliterate import LineB, apply_line_b
from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.transliterate import registry
from parlarr.transliterate.arabic import ArabicTransliterator, romanize, skeleton
from tests.helpers import Golden
from tests.transliterate.test_registry import corpus_golden

ARABIC = ArabicTransliterator()
# Invented sentence: "Good evening, Karim. The sun is hot in the market today."
TOKENS = ["مساء", "الخير", "يا", "كريم.", "الشمس", "حارة", "في", "السوق", "اليوم."]
VOCALIZED = ["مَسَاء", "الْخَيْر", "يَا", "كَرِيم.", "الشَّمْس", "حَارَّة", "فِي", "السُّوق", "الْيَوْم."]


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [
        (
            "ar.ala_lc",
            ["masāʼ", "al-khayr", "yā", "karīm.", "al-shams", "ḥārrah", "fī", "al-sūq", "al-yawm."],
        ),
        (
            "ar.practical",
            ["masa'", "al-khayr", "ya", "karim.", "ash-shams", "harra", "fi", "as-suq", "al-yawm."],
        ),
    ],
)
def test_vocalised_sentence_per_scheme(scheme: str, expected: list[str]) -> None:
    assert ARABIC.transliterate(TOKENS, language="ar", scheme=scheme, vocalized=VOCALIZED) == (
        expected
    )


@pytest.mark.parametrize(
    ("word", "ala_lc", "practical"),
    [
        ("جِدًّا", "jiddan", "jiddan"),  # shadda, tanwin fatha, silent alif
        ("إِلَى", "ilá", "ila"),  # alif maqsura
        ("أَدْهَم", "adʹham", "adham"),  # prime between d and h
        ("سَنَذْهَب", "sanadhhab", "sanadhhab"),  # dh is one letter: no prime
        ("جَائِع", "jāʼiʻ", "ja'i'"),  # hamza and ayn
        ("وَالْبَحْر", "wa-al-baḥr", "wa-al-bahr"),  # prefix before the article
        ("وَالِد", "wālid", "walid"),  # not an article: the lam is vowelled
        ("كِتَابٌ", "kitābun", "kitabun"),  # tanwin damma
        ("آمِن", "āmin", "amin"),  # alif madda
        ("مَسْؤُول", "masʼūl", "mas'ul"),  # hamza on waw, long u
        ("الله", "Allāh", "Allah"),
        ("2024؟", "2024?", "2024?"),  # Latin digits and Arabic punctuation
        ("٣", "3", "3"),  # Arabic-Indic digit
    ],
)
def test_word_table(word: str, ala_lc: str, practical: str) -> None:
    assert romanize(word) == ala_lc
    assert romanize(word, practical=True) == practical


def test_unvocalised_tokens_get_a_consonantal_reading() -> None:
    """vowel_restoration "none": the letters as written, with alif, waw and ya as long vowels."""
    assert ARABIC.transliterate(
        ["أين", "نور", "كتاب", "إسم"], language="ar", scheme="ar.ala_lc"
    ) == [
        "ayn",
        "nūr",
        "ktāb",
        "ism",
    ]


def test_a_vocalised_form_of_another_word_is_ignored() -> None:
    line = ARABIC.transliterate(["كتاب"], language="ar", scheme="ar.ala_lc", vocalized=["قَلَم"])
    assert line == ["ktāb"]
    short = ARABIC.transliterate(["كتاب", "قلم"], language="ar", scheme="ar.ala_lc", vocalized=[])
    assert short == ["ktāb", "qlm"]


def test_vowels_are_requested_only_with_llm_restoration() -> None:
    assert ARABIC.wants_vocalized("ar.ala_lc", TransliterationSettings())
    assert not ARABIC.wants_vocalized(
        "ar.ala_lc", TransliterationSettings(vowel_restoration="none")
    )
    hint = ARABIC.prompt_hint("ar.practical")
    assert "`translit`" in hint and "`vocalized`" in hint and "harakat" in hint
    assert ARABIC.tokenize("صباح  الخير ") == ["صباح", "الخير"]


def test_agrees_compares_consonants() -> None:
    """The LLM's vowels and spelling of them may differ from the library's; consonants decide."""
    assert ARABIC.agrees("Sārah.", "sārah.", scheme="ar.ala_lc")
    assert ARABIC.agrees("al-mahatta", "al-maḥaṭṭah", scheme="ar.ala_lc")
    assert ARABIC.agrees("nūr", "nwr", scheme="ar.ala_lc")
    assert not ARABIC.agrees("kalb", "qalb", scheme="ar.ala_lc")
    assert skeleton("ash-shams") == "shshms"


def test_llm_authority_keeps_the_llm_line() -> None:
    tokens, llm = ["كريم"], ["Karīm"]
    library = ARABIC.transliterate(tokens, language="ar", scheme="ar.ala_lc", vocalized=["كَرِيم"])
    assert registry.choose_line_b(tokens, llm, library, ARABIC, "ar.ala_lc") == (llm, False)
    assert registry.choose_line_b(tokens, ["Kamal"], library, ARABIC, "ar.ala_lc") == (
        ["Kamal"],
        True,
    )


def test_pipeline_line_b_reads_the_llm_vocalised_forms() -> None:
    """Stage 9 with the adapter: the translate call asks for vowels only with LLM restoration,
    and the library reading of the vowelled tokens cross-checks the LLM's line B."""
    plan = LineB("ar", "ar.ala_lc", ARABIC, TransliterationSettings())
    assert plan.spec().want_vocalized
    off = TransliterationSettings(vowel_restoration="none")
    assert not LineB("ar", "ar.ala_lc", ARABIC, off).spec().want_vocalized
    cue = Cue(
        index=4,
        start_ms=0,
        end_ms=1500,
        source="مساء الخير",
        tokens=TOKENS[:2],
        translit=["Masāʼ", "al-khayr"],
        lit=[LitPair(gloss="evening", token=0), LitPair(gloss="good", token=1)],
        natural="Good evening",
    )
    wrong = cue.model_copy(update={"index": 5, "translit": ["Masāʼ", "al-bayt"]})
    out, mismatches = apply_line_b(plan, [cue, wrong], {4: VOCALIZED[:2], 5: VOCALIZED[:2]})
    assert [c.translit for c in out] == [["Masāʼ", "al-khayr"], ["Masāʼ", "al-bayt"]]  # LLM kept
    assert out[0].flags == [] and out[1].flags == ["translit_mismatch"]
    assert mismatches == 1


def test_golden_corpus(golden: Golden) -> None:
    golden.check(corpus_golden("ar"), "transliterate/ar.json")

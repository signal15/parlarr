import pytest

from parlarr.core.scripts import (
    Script,
    dominant_script,
    is_rtl,
    needs_transliteration,
    script_of,
    split_by_script,
)


@pytest.mark.parametrize(
    ("char", "script"),
    [
        ("a", Script.LATIN),
        ("é", Script.LATIN),
        ("Ａ", Script.LATIN),  # fullwidth
        ("ж", Script.CYRILLIC),
        ("λ", Script.GREEK),
        ("ب", Script.ARABIC),
        ("\u064e", Script.ARABIC),  # fatha, a combining mark
        ("ש", Script.HEBREW),
        ("你", Script.HAN),
        ("々", Script.HAN),
        ("あ", Script.HIRAGANA),
        ("カ", Script.KATAKANA),
        ("ｶ", Script.KATAKANA),  # halfwidth
        ("ー", Script.KATAKANA),
        ("한", Script.HANGUL),
        ("ก", Script.THAI),
        ("ກ", Script.LAO),
        ("ក", Script.KHMER),
        ("က", Script.MYANMAR),
        ("क", Script.DEVANAGARI),
        ("\u093e", Script.DEVANAGARI),  # vowel sign aa
        ("ক", Script.BENGALI),
        ("ਕ", Script.GURMUKHI),
        ("ક", Script.GUJARATI),
        ("କ", Script.ORIYA),
        ("க", Script.TAMIL),
        ("క", Script.TELUGU),
        ("ಕ", Script.KANNADA),
        ("ക", Script.MALAYALAM),
        ("ක", Script.SINHALA),
        ("ქ", Script.GEORGIAN),
        ("Ա", Script.ARMENIAN),
        ("ሀ", Script.ETHIOPIC),
        ("Ꮳ", Script.OTHER),  # Cherokee: a letter in a script outside the enum
    ],
)
def test_script_of_letters(char: str, script: Script) -> None:
    assert script_of(char) is script


@pytest.mark.parametrize("char", [" ", "1", ",", "。", "！", "♪", "\u0301", "\u02bb", "-", "\n"])
def test_script_of_neutral_characters_is_none(char: str) -> None:
    assert script_of(char) is None


def test_script_of_rejects_strings() -> None:
    with pytest.raises(ValueError, match="exactly one character"):
        script_of("ab")


def test_dominant_script() -> None:
    assert dominant_script("Привет, Bob!") is Script.CYRILLIC
    assert dominant_script("ab вг") is Script.LATIN  # a tie goes to the first script seen
    assert dominant_script("... 123 ♪") is None
    assert dominant_script("") is None


def test_lesson3_bilingual_chinese_french_cue_splits_by_script() -> None:
    """Spec lesson 3: a bilingual ASS track carries Chinese and French in one cue."""
    line = "我不知道。 Je ne sais pas."
    runs = split_by_script(line)
    assert runs == [(Script.HAN, "我不知道。 "), (Script.LATIN, "Je ne sais pas.")]
    assert "".join(text for _, text in runs) == line
    french = [text.strip() for script, text in runs if script is Script.LATIN]
    assert french == ["Je ne sais pas."]


def test_split_keeps_opening_punctuation_with_the_next_run() -> None:
    assert split_by_script('« Oui » "是的"') == [(Script.LATIN, "« Oui » "), (Script.HAN, '"是的"')]
    assert split_by_script("- Salut\n- 你好") == [
        (Script.LATIN, "- Salut\n"),
        (Script.HAN, "- 你好"),
    ]


def test_split_handles_edges() -> None:
    assert split_by_script("") == []
    assert split_by_script("...!") == [(Script.OTHER, "...!")]
    assert split_by_script("  bonjour  ") == [(Script.LATIN, "  bonjour  ")]
    assert split_by_script("o\u02bbzbek") == [(Script.LATIN, "o\u02bbzbek")]


def test_split_mixed_rtl_and_ltr() -> None:
    runs = split_by_script("שלום means hello")
    assert runs == [(Script.HEBREW, "שלום "), (Script.LATIN, "means hello")]
    assert [is_rtl(script) for script, _ in runs] == [True, False]


def test_rtl_detection() -> None:
    assert {s for s in Script if is_rtl(s)} == {Script.ARABIC, Script.HEBREW}


def test_needs_transliteration() -> None:
    assert not needs_transliteration(Script.LATIN)
    assert not needs_transliteration(Script.OTHER)
    for script in (Script.HAN, Script.CYRILLIC, Script.ARABIC, Script.THAI, Script.DEVANAGARI):
        assert needs_transliteration(script)

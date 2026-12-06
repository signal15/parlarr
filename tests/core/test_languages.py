import pytest

from parlarr.core.languages import Language, all_languages, get_language
from parlarr.core.scripts import Script

# Every language in Sonarr's and Radarr's Language.cs (develop branches, 2026-11), minus the
# placeholders Unknown, Original and Any.
ARR_NAMES = [
    "English", "French", "Spanish", "German", "Italian", "Danish", "Dutch", "Japanese",
    "Icelandic", "Chinese", "Russian", "Polish", "Vietnamese", "Swedish", "Norwegian", "Finnish",
    "Turkish", "Portuguese", "Flemish", "Greek", "Korean", "Hungarian", "Hebrew", "Lithuanian",
    "Czech", "Arabic", "Hindi", "Bulgarian", "Malayalam", "Ukrainian", "Slovak", "Thai",
    "Portuguese (Brazil)", "Spanish (Latino)", "Romanian", "Latvian", "Persian", "Catalan",
    "Croatian", "Serbian", "Bosnian", "Estonian", "Tamil", "Indonesian", "Macedonian",
    "Slovenian", "Azerbaijani", "Uzbek", "Malay", "Urdu", "Romansh", "Georgian", "Irish",
    "Bengali", "Telugu", "Kannada", "Albanian", "Afrikaans", "Marathi", "Tagalog", "Mongolian",
]  # fmt: skip
SPEC_NAMES = ["Cantonese", "Burmese", "Khmer", "Lao", "Thai", "Arabic", "Hebrew", "Korean"]


@pytest.mark.parametrize("name", ARR_NAMES + SPEC_NAMES)
def test_every_arr_and_spec_language_is_known(name: str) -> None:
    assert get_language(name) is not None, name
    assert get_language(name.upper()) == get_language(name)


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("fr", "fr"),
        ("fre", "fr"),
        ("fra", "fr"),
        ("FRE", "fr"),
        ("ger", "de"),
        ("deu", "de"),
        ("chi", "zh"),
        ("zho", "zh"),
        ("cmn", "zh"),
        ("yue", "yue"),
        ("Portuguese (Brazil)", "pt"),
        ("Spanish (Latino)", "es"),
        ("Flemish", "nl"),
        ("Farsi", "fa"),
        ("français", "fr"),
        ("  Japanese ", "ja"),
        ("pt-BR", "pt"),
        ("zh-Hant-TW", "zh"),
        ("en_US", "en"),
        ("yue-HK", "yue"),
        ("sr-Latn-RS", "sr"),
        ("nb-NO", "no"),
        ("fil-PH", "tl"),
        ("iw", "he"),
    ],
)
def test_lookup_by_code_name_and_bcp47(value: str, code: str) -> None:
    lang = get_language(value)
    assert lang is not None
    assert lang.code == code


@pytest.mark.parametrize("value", ["", "Unknown", "Original", "Any", "xx", "xx-YY", "Klingon"])
def test_unknown_values_return_none(value: str) -> None:
    assert get_language(value) is None


def test_codes_and_scripts_of_key_languages() -> None:
    assert get_language("fr") == Language(
        "fr", "French", "français", "fre", "fra", "fra", Script.LATIN, rtl=False
    )
    cantonese = get_language("Cantonese")
    assert cantonese is not None
    assert (cantonese.code, cantonese.iso639_2b, cantonese.iso639_3) == ("yue", None, "yue")
    expected = {
        "zh": Script.HAN,
        "ja": Script.HIRAGANA,
        "ko": Script.HANGUL,
        "ru": Script.CYRILLIC,
        "sr": Script.CYRILLIC,
        "el": Script.GREEK,
        "ar": Script.ARABIC,
        "fa": Script.ARABIC,
        "ur": Script.ARABIC,
        "he": Script.HEBREW,
        "hi": Script.DEVANAGARI,
        "bn": Script.BENGALI,
        "pa": Script.GURMUKHI,
        "th": Script.THAI,
        "lo": Script.LAO,
        "km": Script.KHMER,
        "my": Script.MYANMAR,
        "ka": Script.GEORGIAN,
        "am": Script.ETHIOPIC,
    }
    for code, script in expected.items():
        lang = get_language(code)
        assert lang is not None and lang.script is script, code


def test_rtl_follows_the_script() -> None:
    rtl = {lang.code for lang in all_languages() if lang.rtl}
    assert rtl == {"ar", "fa", "he", "ps", "ur", "yi"}


def test_table_is_consistent() -> None:
    langs = all_languages()
    assert [lang.name for lang in langs] == sorted(lang.name for lang in langs)
    assert len({lang.code for lang in langs}) == len(langs)
    for lang in langs:
        assert len(lang.code) == 2 or lang.code == lang.iso639_3, lang
        assert len(lang.iso639_3) == 3, lang
        assert lang.iso639_2b is None or len(lang.iso639_2b) == 3, lang
        assert get_language(lang.code) is lang
        assert get_language(lang.iso639_3) is lang
        assert get_language(lang.native_name) is lang

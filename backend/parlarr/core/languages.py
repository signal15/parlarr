"""Curated language table and lookup.

Covers every language Sonarr and Radarr list (their ``Language.cs`` tables as of 2026-11) plus
every language the spec names. Regional variants the *arr apps list separately ("Portuguese
(Brazil)", "Spanish (Latino)", "Flemish") and BCP 47 tags resolve to their base language.
"""

from dataclasses import dataclass

from parlarr.core.scripts import Script, is_rtl


@dataclass(frozen=True, slots=True)
class Language:
    code: str  # ISO 639-1 where it exists, else ISO 639-3
    name: str
    native_name: str
    iso639_2b: str | None
    iso639_2t: str | None
    iso639_3: str
    script: Script
    rtl: bool


_S = Script
# code, English name, native name, ISO 639-2/B, 639-2/T, 639-3, script, extra names and codes.
# Japanese is filed under Hiragana: kana identifies it, Han is shared with Chinese.
_TABLE: tuple[tuple[str, str, str, str | None, str | None, str, Script, tuple[str, ...]], ...] = (
    ("af", "Afrikaans", "Afrikaans", "afr", "afr", "afr", _S.LATIN, ()),
    ("sq", "Albanian", "shqip", "alb", "sqi", "sqi", _S.LATIN, ()),
    ("am", "Amharic", "አማርኛ", "amh", "amh", "amh", _S.ETHIOPIC, ()),
    ("ar", "Arabic", "العربية", "ara", "ara", "ara", _S.ARABIC, ()),
    ("hy", "Armenian", "Հայերեն", "arm", "hye", "hye", _S.ARMENIAN, ()),
    ("az", "Azerbaijani", "azərbaycan dili", "aze", "aze", "aze", _S.LATIN, ()),
    ("eu", "Basque", "euskara", "baq", "eus", "eus", _S.LATIN, ()),
    ("be", "Belarusian", "беларуская", "bel", "bel", "bel", _S.CYRILLIC, ()),
    ("bn", "Bengali", "বাংলা", "ben", "ben", "ben", _S.BENGALI, ("Bangla",)),
    ("bs", "Bosnian", "bosanski", "bos", "bos", "bos", _S.LATIN, ()),
    ("bg", "Bulgarian", "български", "bul", "bul", "bul", _S.CYRILLIC, ()),
    ("my", "Burmese", "မြန်မာဘာသာ", "bur", "mya", "mya", _S.MYANMAR, ("Myanmar",)),
    ("yue", "Cantonese", "粵語", None, None, "yue", _S.HAN, ()),
    ("ca", "Catalan", "català", "cat", "cat", "cat", _S.LATIN, ("Valencian",)),
    ("zh", "Chinese", "中文", "chi", "zho", "zho", _S.HAN, ("Mandarin", "cmn")),
    ("hr", "Croatian", "hrvatski", "hrv", "hrv", "hrv", _S.LATIN, ()),
    ("cs", "Czech", "čeština", "cze", "ces", "ces", _S.LATIN, ()),
    ("da", "Danish", "dansk", "dan", "dan", "dan", _S.LATIN, ()),
    ("nl", "Dutch", "Nederlands", "dut", "nld", "nld", _S.LATIN, ("Flemish",)),
    ("en", "English", "English", "eng", "eng", "eng", _S.LATIN, ()),
    ("et", "Estonian", "eesti", "est", "est", "est", _S.LATIN, ()),
    ("fi", "Finnish", "suomi", "fin", "fin", "fin", _S.LATIN, ()),
    ("fr", "French", "français", "fre", "fra", "fra", _S.LATIN, ()),
    ("gl", "Galician", "galego", "glg", "glg", "glg", _S.LATIN, ()),
    ("ka", "Georgian", "ქართული", "geo", "kat", "kat", _S.GEORGIAN, ()),
    ("de", "German", "Deutsch", "ger", "deu", "deu", _S.LATIN, ()),
    ("el", "Greek", "Ελληνικά", "gre", "ell", "ell", _S.GREEK, ("Modern Greek",)),
    ("gu", "Gujarati", "ગુજરાતી", "guj", "guj", "guj", _S.GUJARATI, ()),
    ("he", "Hebrew", "עברית", "heb", "heb", "heb", _S.HEBREW, ("iw",)),
    ("hi", "Hindi", "हिन्दी", "hin", "hin", "hin", _S.DEVANAGARI, ()),
    ("hu", "Hungarian", "magyar", "hun", "hun", "hun", _S.LATIN, ()),
    ("is", "Icelandic", "íslenska", "ice", "isl", "isl", _S.LATIN, ()),
    ("id", "Indonesian", "Bahasa Indonesia", "ind", "ind", "ind", _S.LATIN, ()),
    ("ga", "Irish", "Gaeilge", "gle", "gle", "gle", _S.LATIN, ()),
    ("it", "Italian", "italiano", "ita", "ita", "ita", _S.LATIN, ()),
    ("ja", "Japanese", "日本語", "jpn", "jpn", "jpn", _S.HIRAGANA, ()),
    ("kn", "Kannada", "ಕನ್ನಡ", "kan", "kan", "kan", _S.KANNADA, ()),
    ("kk", "Kazakh", "қазақ тілі", "kaz", "kaz", "kaz", _S.CYRILLIC, ()),
    ("km", "Khmer", "ខ្មែរ", "khm", "khm", "khm", _S.KHMER, ("Central Khmer", "Cambodian")),
    ("ko", "Korean", "한국어", "kor", "kor", "kor", _S.HANGUL, ()),
    ("lo", "Lao", "ລາວ", "lao", "lao", "lao", _S.LAO, ("Laotian",)),
    ("lv", "Latvian", "latviešu", "lav", "lav", "lav", _S.LATIN, ()),
    ("lt", "Lithuanian", "lietuvių", "lit", "lit", "lit", _S.LATIN, ()),
    ("mk", "Macedonian", "македонски", "mac", "mkd", "mkd", _S.CYRILLIC, ()),
    ("ms", "Malay", "Bahasa Melayu", "may", "msa", "msa", _S.LATIN, ()),
    ("ml", "Malayalam", "മലയാളം", "mal", "mal", "mal", _S.MALAYALAM, ()),
    ("mr", "Marathi", "मराठी", "mar", "mar", "mar", _S.DEVANAGARI, ()),
    ("mn", "Mongolian", "монгол", "mon", "mon", "mon", _S.CYRILLIC, ()),
    ("ne", "Nepali", "नेपाली", "nep", "nep", "nep", _S.DEVANAGARI, ()),
    (
        "no",
        "Norwegian",
        "norsk",
        "nor",
        "nor",
        "nor",
        _S.LATIN,
        ("nb", "nob", "nn", "nno", "Norwegian Bokmål", "Norwegian Bokmal", "Norwegian Nynorsk"),
    ),
    ("or", "Odia", "ଓଡ଼ିଆ", "ori", "ori", "ori", _S.ORIYA, ("Oriya",)),
    ("ps", "Pashto", "پښتو", "pus", "pus", "pus", _S.ARABIC, ("Pushto",)),
    ("fa", "Persian", "فارسی", "per", "fas", "fas", _S.ARABIC, ("Farsi",)),
    ("pl", "Polish", "polski", "pol", "pol", "pol", _S.LATIN, ()),
    (
        "pt",
        "Portuguese",
        "português",
        "por",
        "por",
        "por",
        _S.LATIN,
        ("Portuguese (Brazil)", "Brazilian Portuguese"),
    ),
    ("pa", "Punjabi", "ਪੰਜਾਬੀ", "pan", "pan", "pan", _S.GURMUKHI, ("Panjabi",)),
    ("ro", "Romanian", "română", "rum", "ron", "ron", _S.LATIN, ("Moldavian", "Moldovan")),
    ("rm", "Romansh", "rumantsch", "roh", "roh", "roh", _S.LATIN, ()),
    ("ru", "Russian", "русский", "rus", "rus", "rus", _S.CYRILLIC, ()),
    ("sr", "Serbian", "српски", "srp", "srp", "srp", _S.CYRILLIC, ()),
    ("si", "Sinhala", "සිංහල", "sin", "sin", "sin", _S.SINHALA, ("Sinhalese",)),
    ("sk", "Slovak", "slovenčina", "slo", "slk", "slk", _S.LATIN, ()),
    ("sl", "Slovenian", "slovenščina", "slv", "slv", "slv", _S.LATIN, ("Slovene",)),
    (
        "es",
        "Spanish",
        "español",
        "spa",
        "spa",
        "spa",
        _S.LATIN,
        ("Spanish (Latino)", "Latin American Spanish", "Castilian"),
    ),
    ("sw", "Swahili", "Kiswahili", "swa", "swa", "swa", _S.LATIN, ()),
    ("sv", "Swedish", "svenska", "swe", "swe", "swe", _S.LATIN, ()),
    ("tl", "Tagalog", "Tagalog", "tgl", "tgl", "tgl", _S.LATIN, ("Filipino", "fil")),
    ("ta", "Tamil", "தமிழ்", "tam", "tam", "tam", _S.TAMIL, ()),
    ("te", "Telugu", "తెలుగు", "tel", "tel", "tel", _S.TELUGU, ()),
    ("th", "Thai", "ไทย", "tha", "tha", "tha", _S.THAI, ()),
    ("tr", "Turkish", "Türkçe", "tur", "tur", "tur", _S.LATIN, ()),
    ("uk", "Ukrainian", "українська", "ukr", "ukr", "ukr", _S.CYRILLIC, ()),
    ("ur", "Urdu", "اردو", "urd", "urd", "urd", _S.ARABIC, ()),
    ("uz", "Uzbek", "oʻzbekcha", "uzb", "uzb", "uzb", _S.LATIN, ()),
    ("vi", "Vietnamese", "Tiếng Việt", "vie", "vie", "vie", _S.LATIN, ()),
    ("cy", "Welsh", "Cymraeg", "wel", "cym", "cym", _S.LATIN, ()),
    ("yi", "Yiddish", "ייִדיש", "yid", "yid", "yid", _S.HEBREW, ()),
)

_LANGUAGES = tuple(
    Language(code, name, native, b, t, iso3, script, is_rtl(script))
    for code, name, native, b, t, iso3, script, _ in _TABLE
)


def _build_index() -> dict[str, Language]:
    index: dict[str, Language] = {}
    for lang, row in zip(_LANGUAGES, _TABLE, strict=True):
        keys = (lang.code, lang.iso639_2b, lang.iso639_2t, lang.iso639_3, lang.name)
        for key in (*keys, lang.native_name, *row[7]):
            if key is None:
                continue
            if index.setdefault(key.casefold(), lang) is not lang:
                raise RuntimeError(f"language key {key!r} is ambiguous")
    return index


_INDEX = _build_index()


def get_language(value: str) -> Language | None:
    """Look up a language by ISO 639 code, English, native or *arr name, or BCP 47 tag.

    Returns ``None`` for unknown values and for the *arr placeholders "Unknown", "Original"
    and "Any".
    """
    key = value.strip().casefold()
    if lang := _INDEX.get(key):
        return lang
    base = key.replace("_", "-").split("-", 1)[0]
    return _INDEX.get(base) if base != key and 2 <= len(base) <= 3 else None


def language_names(language: Language) -> tuple[str, ...]:
    """Every name and code ``get_language`` resolves to the language, casefolded: ISO 639
    codes, English and native names, and the extra names of the table."""
    return tuple(key for key, lang in _INDEX.items() if lang is language)


def all_languages() -> tuple[Language, ...]:
    """Every known language, sorted by English name."""
    return _LANGUAGES

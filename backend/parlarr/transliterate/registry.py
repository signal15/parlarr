"""Lazy adapter registry, scheme catalogue and the line B choice (02-contracts.md section 5).

Adapters are imported on first use. An adapter lists the modules of the ``translit`` extra it
needs in ``requires``; when one is missing, ``get()`` returns None and the language falls back
to the LLM-only scheme.
"""

import importlib
import importlib.util
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from parlarr.core.languages import get_language
from parlarr.core.scripts import Script, needs_transliteration, script_of
from parlarr.transliterate.base import LLM_SCHEME, SchemeInfo, TranslitAuthority, Transliterator

EXTRA = "translit"
_CYRILLIC = "parlarr.transliterate.cyrillic:CyrillicTransliterator"

ADAPTERS: dict[str, str] = {
    **dict.fromkeys(("ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg", "mn"), _CYRILLIC),
    "ko": "parlarr.transliterate.korean:KoreanTransliterator",
    "zh": "parlarr.transliterate.chinese:MandarinTransliterator",
    "yue": "parlarr.transliterate.chinese:CantoneseTransliterator",
    "ja": "parlarr.transliterate.japanese:JapaneseTransliterator",
    "ar": "parlarr.transliterate.arabic:ArabicTransliterator",
    "he": "parlarr.transliterate.hebrew:HebrewTransliterator",
    "th": "parlarr.transliterate.thai:ThaiTransliterator",
    "lo": "parlarr.transliterate.sea:LaoTransliterator",
    "km": "parlarr.transliterate.sea:KhmerTransliterator",
    "my": "parlarr.transliterate.sea:BurmeseTransliterator",
    **dict.fromkeys(
        ("hi", "mr", "ne", "sa", "bn", "pa", "gu", "or", "ta", "te", "kn", "ml", "si"),
        "parlarr.transliterate.indic:IndicTransliterator",
    ),
}
# A language whose default is not its adapter's: ISO 15919 tells short e and o from long ē and ō,
# which the Dravidian scripts and Sinhala spell apart and IAST cannot (pēcukiṟēṉ, kēraḷaṁ).
DEFAULT_SCHEMES: dict[str, str] = dict.fromkeys(("ta", "te", "kn", "ml", "si"), "indic.iso15919")
# A language whose authority is not its adapter's: Bengali spelling does not show which final
# inherent vowels are spoken (ছিল chhilo, করল korlo, ভাল bhalo, but জল jol), so the LLM's reading
# is line B and the library, which drops every final one, cross-checks it.
AUTHORITIES: dict[str, TranslitAuthority] = {"bn": TranslitAuthority.LLM}
# Schemes whose line B is kana; every other scheme writes the Latin alphabet.
_KANA_SCHEMES = frozenset({"ja.hiragana", "ja.katakana"})


@dataclass(frozen=True)
class Availability:
    available: bool
    missing_extra: str | None  # "translit" when the optional dependency is not installed


@cache
def _adapter_class(path: str) -> Any:
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


@cache
def _instance(path: str) -> Transliterator:
    adapter: Transliterator = _adapter_class(path)()
    return adapter


def availability(language: str) -> Availability:
    path = ADAPTERS.get(language)
    if path is None:
        return Availability(available=False, missing_extra=None)
    requires: tuple[str, ...] = getattr(_adapter_class(path), "requires", ())
    missing = any(importlib.util.find_spec(module) is None for module in requires)
    return Availability(available=not missing, missing_extra=EXTRA if missing else None)


def get(language: str) -> Transliterator | None:
    """The adapter for ``language``; None if there is none or its extra is not installed."""
    if not availability(language).available:
        return None
    return _instance(ADAPTERS[language])


def schemes_for(language: str) -> list[SchemeInfo]:
    """The adapter's schemes (the language's default first), or the LLM-only scheme if the script
    needs a transliteration line and no adapter is usable."""
    adapter = get(language)
    if adapter is not None:
        default = DEFAULT_SCHEMES.get(language, adapter.default_scheme)
        return sorted(adapter.schemes, key=lambda scheme: scheme.id != default)
    lang = get_language(language)
    return [LLM_SCHEME] if lang is not None and needs_transliteration(lang.script) else []


def resolve_scheme(language: str, configured: str | None) -> str | None:
    """``configured`` if the language offers it, else its default; None = no line B."""
    ids = [scheme.id for scheme in schemes_for(language)]
    if not ids:
        return None
    return configured if configured in ids else ids[0]


def choose_line_b(
    tokens: Sequence[str],
    llm: Sequence[str] | None,
    library: Sequence[str] | None,
    adapter: Transliterator | None,
    scheme: str,
    *,
    language: str = "",
) -> tuple[list[str] | None, bool]:
    """Pick line B by authority (``language``'s entry in AUTHORITIES, else the adapter's) and
    report a mismatch (any token where ``agrees()`` is False) for ``translit_mismatch``. An entry
    on the chosen side that is blank, or in the wrong script for the scheme (romaji for a kana
    scheme, a native glyph for a romanisation) while the other side's is right, comes from the
    other side. Where the sides agree, the library's entry takes
    the LLM's capital first letter (names)."""
    llm_line = list(llm) if llm is not None and len(llm) == len(tokens) else None
    lib_line = list(library) if library is not None and len(library) == len(tokens) else None
    if adapter is None or lib_line is None:
        return llm_line, False
    if llm_line is None:
        return lib_line, False
    authority = AUTHORITIES.get(language, adapter.authority)
    library_first = authority is TranslitAuthority.LIBRARY
    line, mismatch = [], False
    for token, said, read in zip(tokens, llm_line, lib_line, strict=True):
        agree = adapter.agrees(said, read, scheme=scheme, token=token)
        mismatch |= not agree
        if library_first:
            first, second = (_capitalised(read, said) if agree else read), said
        else:
            first, second = said, read
        wrong = not _in_script(first, scheme) and _in_script(second, scheme) and second.strip()
        line.append(second if not first.strip() or wrong else first)
    return line, mismatch


def _in_script(text: str, scheme: str) -> bool:
    """Every letter of ``text`` is in the script line B uses for ``scheme``."""
    allowed = {Script.HIRAGANA, Script.KATAKANA} if scheme in _KANA_SCHEMES else {Script.LATIN}
    return {script_of(char) for char in text} <= {*allowed, None}


def _capitalised(library: str, llm: str) -> str:
    """``library`` with a capital first letter when ``llm`` has one (a name: Jimin)."""
    first = next((char for char in llm if char.isalpha()), "")
    at = next((n for n, char in enumerate(library) if char.isalpha()), None)
    if at is None or not first.isupper():
        return library
    return library[:at] + library[at].upper() + library[at + 1 :]

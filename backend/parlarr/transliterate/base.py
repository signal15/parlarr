"""The transliterator protocol, scheme catalogue entries and the LLM-only scheme
(02-contracts.md section 5)."""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from parlarr.settings.sections.transliteration import TransliterationSettings


@dataclass(frozen=True)
class SchemeInfo:
    id: str  # "cyrillic.bgn_pcgn"
    name: str  # "BGN/PCGN"
    description: str
    languages: tuple[str, ...]  # ("*",) for LLM_SCHEME


class TranslitAuthority(StrEnum):
    LIBRARY = "library"  # library output is line B; LLM output only cross-checks
    LLM = "llm"  # LLM output is line B (polyphones, readings, vowels); library cross-checks


class Transliterator(Protocol):
    languages: frozenset[str]
    schemes: tuple[SchemeInfo, ...]
    default_scheme: str
    authority: TranslitAuthority

    def prompt_hint(self, scheme: str) -> str: ...
    def wants_vocalized(self, scheme: str, settings: TransliterationSettings) -> bool: ...
    def tokenize(self, text: str) -> list[str]: ...  # preview only
    def transliterate(
        self,
        tokens: Sequence[str],
        *,
        language: str,
        scheme: str,
        vocalized: Sequence[str] | None = None,
    ) -> list[str]: ...  # len == len(tokens); sync
    # ``token`` is the source token both sides read: Mandarin checks the LLM's syllables against
    # every reading of its characters.
    def agrees(self, llm: str, library: str, *, scheme: str, token: str = "") -> bool: ...


LLM_SCHEME = SchemeInfo(
    id="llm.default",
    name="LLM",
    description="The translation model romanises each token; no library cross-check.",
    languages=("*",),
)
LLM_HINT = (
    "Write `translit` in the Latin alphabet with the most widely used standard romanisation "
    "of the language, keeping each token's punctuation. Where that romanisation marks tones, "
    "write the tone marks."
)


# CJK punctuation without a compatibility decomposition (NFKC handles the full-width forms).
_CJK_PUNCT = str.maketrans({"。": ".", "、": ",", "「": "“", "」": "”", "『": "‘", "』": "’"})


def latin_punct(text: str) -> str:
    """Full-width and CJK punctuation, digits and letters in their Latin forms ("？" -> "?")."""
    return unicodedata.normalize("NFKC", text).translate(_CJK_PUNCT)


# Apostrophes, primes and hyphens that schemes use as separators or soft/hard sign marks.
_MARKS = frozenset("'’ʼʹʺ”\"-‐·")


def fold(text: str) -> str:
    """Comparison form of a romanisation: lower case, without diacritics, punctuation,
    separators or spaces."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if c not in _MARKS and c.isalnum())

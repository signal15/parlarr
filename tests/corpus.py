"""Invented dialogue corpus (docs/design/04-testing.md section 7 and Appendix A).

Copied verbatim from the doc.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

CORPUS_DIR = Path(__file__).parent / "fixtures" / "corpus"
LANGUAGES = ("fr", "es", "de", "ja", "zh", "ru", "ar", "he", "ko", "th", "hi")
UNSPACED = frozenset({"ja", "zh", "th"})


@cache
def corpus(language: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((CORPUS_DIR / f"{language}.json").read_text(encoding="utf-8"))
    return data


def lines(language: str) -> list[dict[str, Any]]:
    return list(corpus(language)["lines"])


def by_text(language: str) -> dict[str, dict[str, Any]]:
    return {line["text"]: line for line in corpus(language)["lines"]}


def tagged(language: str, tag: str) -> list[dict[str, Any]]:
    return [line for line in corpus(language)["lines"] if tag in line["tags"]]

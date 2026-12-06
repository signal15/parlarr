"""Invariants of the invented dialogue corpus (docs/design/04-testing.md section 7.1).

Copied verbatim from the doc.
"""

import unicodedata

import pytest

from tests.corpus import LANGUAGES, UNSPACED, corpus


@pytest.mark.parametrize("language", LANGUAGES)
def test_corpus_lines_are_consistent(language: str) -> None:
    data = corpus(language)
    assert data["language"] == language
    ids = [line["id"] for line in data["lines"]]
    assert len(ids) == len(set(ids))
    for line in data["lines"]:
        tokens = line["tokens"]
        assert tokens and all(tokens), line["id"]
        if not line["notes"]:
            joined = ("" if language in UNSPACED else " ").join(tokens)
            assert unicodedata.normalize("NFC", joined) == unicodedata.normalize(
                "NFC", line["text"]
            ), line["id"]
        indices = [index for _, index in line["lit"]]
        assert indices == sorted(indices), line["id"]
        assert all(gloss and 0 <= index < len(tokens) for gloss, index in line["lit"]), line["id"]
        for key in ("translit", "vocalized"):
            assert line[key] is None or len(line[key]) == len(tokens), (line["id"], key)
        assert (line["translit"] is None) == (data["translit_scheme"] is None), line["id"]
        assert line["natural"], line["id"]

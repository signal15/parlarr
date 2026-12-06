"""TRANSLATION_SCHEMA conformance with docs/design/02-contracts.md section 4.3."""

from __future__ import annotations

import json
from typing import Any

import pytest

from parlarr.translate.batch import TranslitSpec, validate_batch
from parlarr.translate.schema import TRANSLATION_SCHEMA
from tests.corpus import LANGUAGES, lines
from tests.translate.helpers import batch

CONTRACT_SCHEMA = """
{
  "type": "object",
  "additionalProperties": false,
  "required": ["cues"],
  "properties": {
    "cues": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["i", "tokens", "translit", "vocalized", "lit", "natural", "notes"],
        "properties": {
          "i": {"type": "integer"},
          "tokens": {"type": "array", "items": {"type": "string"}},
          "translit": {"anyOf": [{"type": "array", "items": {"type": "string"}},
                                 {"type": "null"}]},
          "vocalized": {"anyOf": [{"type": "array", "items": {"type": "string"}},
                                  {"type": "null"}]},
          "lit": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["gloss", "token"],
              "properties": {"gloss": {"type": "string"}, "token": {"type": "integer"}}
            }
          },
          "natural": {"type": "string"},
          "notes": {"type": "array", "items": {"type": "string"}}
        }
      }
    }
  }
}
"""

# The invented example item of the contract.
CONTRACT_ITEM = {
    "i": 41,
    "tokens": ["Tu", "n'as", "pas", "vu", "mon", "vélo?"],
    "translit": None,
    "vocalized": None,
    "lit": [
        {"gloss": "you", "token": 0},
        {"gloss": "have", "token": 1},
        {"gloss": "not", "token": 1},
        {"gloss": "seen", "token": 3},
        {"gloss": "my", "token": 4},
        {"gloss": "bike", "token": 5},
    ],
    "natural": "Haven't you seen my bike?",
    "notes": [],
}


def test_schema_matches_the_contract_exactly() -> None:
    assert json.loads(json.dumps(TRANSLATION_SCHEMA)) == json.loads(CONTRACT_SCHEMA)


def test_schema_is_strict_mode_compatible() -> None:
    """Strict structured outputs need every object closed and every property required."""

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert sorted(node["required"]) == sorted(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(TRANSLATION_SCHEMA)


def test_contract_example_item_is_valid() -> None:
    request = batch(1, first=41)
    valid, problems = validate_batch({"cues": [CONTRACT_ITEM]}, request)
    assert problems == []
    assert valid[0].model_dump(mode="json")["lit"][2] == ["not", 1]


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_corpus_line_in_object_form_is_valid(language: str) -> None:
    corpus = lines(language)
    request = batch(len(corpus), language=language)
    spec = None
    if corpus[0]["translit"] is not None:
        spec = TranslitSpec(
            scheme="test", instructions="", want_vocalized=corpus[0]["vocalized"] is not None
        )
        request = request.model_copy(update={"translit": spec})
    items = [
        {
            "i": n + 1,
            **{key: line[key] for key in ("tokens", "translit", "vocalized", "natural", "notes")},
            "lit": [{"gloss": gloss, "token": token} for gloss, token in line["lit"]],
        }
        for n, line in enumerate(corpus)
    ]
    valid, problems = validate_batch({"cues": items}, request)
    assert problems == []
    assert len(valid) == len(corpus)

"""validate_batch rules (docs/design/02-contracts.md section 4.2, spec section 1 lesson 6)."""

from __future__ import annotations

from typing import Any

import pytest

from parlarr.translate.batch import EMPTY_LIT, TranslitSpec, validate_batch
from tests.translate.helpers import batch


def item(i: int = 1, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "i": i,
        "tokens": ["C'est", "ouf,", "on", "rentre", "!"],
        "translit": None,
        "vocalized": None,
        "lit": [
            {"gloss": "it", "token": 0},
            {"gloss": "is", "token": 0},
            {"gloss": "crazy", "token": 1},
            {"gloss": "we", "token": 2},
            {"gloss": "go home", "token": 3},
        ],
        "natural": "That's wild, we're going home!",
        "notes": [],
    }
    return base | changes


def test_lesson6_one_to_many_many_to_one_and_unglossed_tokens_are_valid() -> None:
    valid, problems = validate_batch({"cues": [item()]}, batch(1))
    assert problems == []
    assert [(p.gloss, p.token) for p in valid[0].lit][:2] == [("it", 0), ("is", 0)]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        pytest.param(
            {"lit": [{"gloss": "it", "token": 5}]},
            "lit[0].token 5 is out of range (5 tokens)",
            id="index-past-end",
        ),
        pytest.param(
            {"lit": [{"gloss": "it", "token": -1}]},
            "lit[0].token -1 is out of range (5 tokens)",
            id="negative-index",
        ),
        pytest.param(
            {"lit": [{"gloss": "it", "token": "0"}]}, "lit[0].token must be an integer", id="string"
        ),
        pytest.param(
            {"lit": [{"gloss": "it", "token": True}]}, "lit[0].token must be an integer", id="bool"
        ),
        pytest.param({"lit": [{"gloss": " ", "token": 0}]}, "lit[0].gloss is empty", id="gloss"),
        pytest.param(
            {"lit": ["it"]}, "lit[0] must be an object with gloss and token", id="lit-item"
        ),
        pytest.param({"lit": None}, "lit must be a list", id="lit-null"),
        pytest.param({"lit": []}, EMPTY_LIT, id="empty-lit"),
        pytest.param(
            {"tokens": []}, "tokens must be a non-empty list of non-empty strings", id="no-tokens"
        ),
        pytest.param(
            {"tokens": ["a", ""]},
            "tokens must be a non-empty list of non-empty strings",
            id="empty-token",
        ),
        pytest.param({"natural": ""}, "natural is empty", id="natural"),
        pytest.param({"notes": [1]}, "notes must be a list of strings", id="notes"),
    ],
)
def test_invalid_items_are_problems(changes: dict[str, Any], message: str) -> None:
    valid, problems = validate_batch({"cues": [item(**changes)]}, batch(1))
    assert valid == []
    assert [(p.i, p.message) for p in problems] == [(1, message)]


def test_empty_lit_carries_the_parsed_cue_and_is_valid_without_letters() -> None:
    _, (problem,) = validate_batch({"cues": [item(lit=[])]}, batch(1))
    assert problem.cue is not None and problem.cue.lit == [] and problem.cue.tokens[0] == "C'est"
    # Nothing to gloss: music notes, digits and punctuation may keep an empty lit.
    letterless = item(tokens=["\u266a", "42", "!"], lit=[], natural="(music)")
    valid, problems = validate_batch({"cues": [letterless]}, batch(1))
    assert problems == [] and valid[0].lit == []


def test_array_form_lit_pairs_are_accepted() -> None:
    valid, problems = validate_batch({"cues": [item(lit=[["it", 0], ["is", 0]])]}, batch(1))
    assert problems == [] and len(valid[0].lit) == 2


def test_missing_duplicate_and_unrequested_cues_are_problems() -> None:
    answer = {"cues": [item(1), item(2), item(2), item(9), {"i": "x"}, "junk"]}
    valid, problems = validate_batch(answer, batch(3))
    assert [cue.i for cue in valid] == [1]
    assert sorted((p.i, p.message) for p in problems) == [
        (2, "appears more than once"),
        (3, "missing from the answer"),
        (9, "was not requested"),
    ]


@pytest.mark.parametrize("data", [{}, {"cues": "nope"}, {"other": []}])
def test_answer_without_cues_reports_every_cue_missing(data: dict[str, Any]) -> None:
    valid, problems = validate_batch(data, batch(2))
    assert valid == [] and [p.message for p in problems] == ["missing from the answer"] * 2


def test_valid_cues_come_back_in_request_order() -> None:
    valid, _ = validate_batch({"cues": [item(3), item(1), item(2)]}, batch(3))
    assert [cue.i for cue in valid] == [1, 2, 3]


def test_translit_and_vocalized_need_one_entry_per_token_when_requested() -> None:
    spec = TranslitSpec(scheme="test", instructions="", want_vocalized=True)
    request = batch(1, translit=spec)
    five = ["a", "b", "c", "d", ""]
    valid, problems = validate_batch({"cues": [item(translit=five, vocalized=five)]}, request)
    assert problems == [] and valid[0].translit == five and valid[0].vocalized == five
    _, problems = validate_batch({"cues": [item(translit=None, vocalized=five)]}, request)
    assert problems[0].message == "translit must have one string per token (5)"
    _, problems = validate_batch({"cues": [item(translit=five, vocalized=["a"])]}, request)
    assert problems[0].message == "vocalized must have one string per token (5)"


def test_unrequested_translit_is_dropped() -> None:
    valid, problems = validate_batch({"cues": [item(translit=["x"], vocalized=["y"])]}, batch(1))
    assert problems == [] and valid[0].translit is None and valid[0].vocalized is None


def test_missing_notes_count_as_none() -> None:
    valid, problems = validate_batch({"cues": [item(notes=None)]}, batch(1))
    assert problems == [] and valid[0].notes == []


def test_extra_keys_in_an_answer_are_ignored() -> None:
    valid, problems = validate_batch({"cues": [item(path="/etc/passwd", extra=3)]}, batch(1))
    assert problems == []
    fields = {"i", "tokens", "translit", "vocalized", "lit", "natural", "notes"}
    assert set(valid[0].model_dump()) == fields

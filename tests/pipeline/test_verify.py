import json
from pathlib import Path

import pytest
from pydantic import Field

from parlarr.core.models import Cue, CueFlag, LitPair, SourceCue
from parlarr.pipeline.verify import VerifyIssue, fill_in, left_out, source_similarity, verify
from parlarr.settings.sections.processing import VerifyConfig

CUES = Path(__file__).parents[1] / "fixtures" / "cues"
CONFIG = VerifyConfig()


class PreparedCue(SourceCue):
    """Stand-in for pipeline.models.PreparedCue (PR-10, docs/design/02-contracts.md 6.4)."""

    original_text: str | None = None
    whisper_text: str | None = None
    confidence: float | None = None
    flags: list[str] = Field(default_factory=list)


def load(name: str) -> list[Cue]:
    return [Cue.model_validate(c) for c in json.loads((CUES / name).read_text("utf-8"))]


def prepared_for(cues: list[Cue]) -> list[PreparedCue]:
    return [
        PreparedCue(index=c.index, start_ms=c.start_ms, end_ms=c.end_ms, text=c.source)
        for c in cues
    ]


def codes(report_issues: list[VerifyIssue]) -> list[tuple[int, str]]:
    return [(i.index, i.code) for i in report_issues]


def test_verify_passes_clean_cues() -> None:
    cues = load("fr.json")
    report = verify(prepared_for(cues), cues, CONFIG)
    assert report.passed
    assert report.issues == []
    assert report.cue_count == 5


def test_verify_flags_missing_cues() -> None:
    cues = load("fr.json")
    report = verify(prepared_for(cues), cues[:3], CONFIG)
    assert codes(report.issues) == [(3, "missing"), (4, "missing")]
    assert not report.passed


def test_lesson6_verify_flags_bad_token_index() -> None:
    cues = load("fr.json")
    # A cue that bypassed validation (a stored row, model_construct) with a gloss pointing past
    # the last token, and a cue whose index does not exist in the prepared set.
    broken = Cue.model_construct(
        **{**cues[1].__dict__, "lit": [LitPair(gloss="no", token=0), LitPair(gloss="x", token=6)]}
    )
    stray = cues[2].model_copy(update={"index": 99})
    report = verify(prepared_for(cues), [cues[0], broken, stray, cues[3], cues[4]], CONFIG)
    assert (1, "bad_index") in codes(report.issues)
    assert (99, "bad_index") in codes(report.issues)
    assert (2, "missing") in codes(report.issues)
    assert not report.passed


def test_lesson7_contamination_guard_flags_swapped_batch() -> None:
    # Two parallel batches wrote each other's results: batch 0-1 got the translations of 2-3.
    cues = load("fr.json")[:4]
    prepared = prepared_for(cues)
    swapped = [
        cues[2].model_copy(
            update={"index": 0, "start_ms": cues[0].start_ms, "end_ms": cues[0].end_ms}
        ),
        cues[3].model_copy(
            update={"index": 1, "start_ms": cues[1].start_ms, "end_ms": cues[1].end_ms}
        ),
        cues[2],
        cues[3],
    ]
    report = verify(prepared, swapped, CONFIG)
    assert codes(report.issues) == [(0, "low_similarity"), (1, "low_similarity")]
    assert report.passed  # not blocking: the verify stage re-translates these cues


def test_verify_tolerates_source_fixes() -> None:
    cues = load("fr.json")
    prepared = prepared_for(cues)
    prepared[4] = prepared[4].model_copy(update={"text": "Yanis arête de crier les voisin dorment"})
    assert verify(prepared, cues, CONFIG).issues == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("natural", "  ", id="natural"),
        pytest.param("tokens", ["Salut", " "], id="token"),
        pytest.param("lit", [], id="lit"),
        pytest.param("lit", [LitPair(gloss="", token=0)], id="gloss"),
    ],
)
def test_verify_flags_empty_fields(field: str, value: object) -> None:
    cues = load("fr.json")
    broken = Cue.model_construct(**{**cues[0].__dict__, field: value})
    report = verify(prepared_for(cues), [broken, *cues[1:]], CONFIG)
    assert (0, "empty_field") in codes(report.issues)
    assert not report.passed


def test_verify_accepts_an_empty_lit_when_no_token_has_a_letter() -> None:
    cues = load("fr.json")
    music = cues[0].model_copy(
        update={"tokens": ["\u266a", "42"], "source": "\u266a 42", "lit": []}
    )
    report = verify(prepared_for([music, *cues[1:]]), [music, *cues[1:]], CONFIG)
    assert report.issues == []


def test_fill_in_leaves_out_the_gloss_and_transliteration_lines() -> None:
    """Issue #12: what verification still finds empty or misaligned is left out and flagged;
    an empty translation stays and still fails."""
    cues = load("he.json")
    glossless = cues[0].model_copy(update={"lit": [], "translit": ["boqer"]})
    blank = cues[1].model_copy(update={"translit": ["", "tov"]})  # two tokens, one left blank
    untranslated = cues[2].model_copy(update={"lit": [], "natural": " "})
    assert [left_out(c) for c in (glossless, blank, untranslated)] == [
        ["gloss", "transliteration"], ["transliteration"], ["gloss"]
    ]  # fmt: skip
    filled = [fill_in(c) for c in (glossless, blank, untranslated)]
    assert [(c.lit == [], c.translit is None) for c in filled] == [
        (True, True), (False, True), (True, False)
    ]  # fmt: skip
    assert all(CueFlag.NEEDS_GLOSS in c.flags for c in filled)
    report = verify(prepared_for(cues), [*filled, *cues[3:]], CONFIG)
    assert codes(report.issues) == [(2, "empty_field")]
    assert report.issues[0].message == "empty natural"


def test_verify_flags_translit_length() -> None:
    cues = load("he.json")
    broken = Cue.model_construct(**{**cues[0].__dict__, "translit": ["boqer"]})
    report = verify(prepared_for(cues), [broken, *cues[1:]], CONFIG)
    assert codes(report.issues) == [(0, "translit_length")]
    assert not report.passed


def test_verify_flags_duplicate_run_over_different_lines() -> None:
    cues = load("fr.json")
    stuck = [c.model_copy(update={"natural": "I don't know."}) for c in cues]
    report = verify(prepared_for(cues), stuck, CONFIG)
    assert codes(report.issues) == [(i, "duplicate_run") for i in range(5)]
    assert report.passed


def test_verify_accepts_short_runs_and_genuinely_repeated_lines() -> None:
    cues = load("fr.json")
    short = [c.model_copy(update={"natural": "I don't know."}) for c in cues[:3]] + cues[3:]
    assert verify(prepared_for(cues), short, CONFIG).issues == []
    repeated = [
        cues[0].model_copy(update={"index": k, "start_ms": k * 4000, "end_ms": k * 4000 + 3000})
        for k in range(5)
    ]
    assert verify(prepared_for(repeated), repeated, CONFIG).issues == []


def test_source_similarity_compares_letters_of_any_script() -> None:
    assert source_similarity("C'est ouf, on a raté", "c est OUF on a rate") > 0.9
    assert source_similarity("בוקר טוב, דני.", "בוקר טוב דני") == 1.0
    assert source_similarity("Salut Margaux", "Tu veux un café ou un thé ?") < 0.5
    assert source_similarity("...", "Salut") == 0.0

"""Verification of merged cues (spec section 3, stage 8; the prototype's ``merge.py`` checks):
index ranges, counts, the fuzzy source match that catches batches swapping cues (lesson 7),
empty fields and runs of one translation repeated over different lines. ``fill_in`` leaves out
the gloss or transliteration line of a cue that still lacks one (flag ``needs_gloss``).
"""

import difflib
from collections.abc import Sequence
from typing import Any, Literal

from parlarr.core.models import CamelModel, Cue, CueFlag
from parlarr.pipeline.merge import PreparedLike
from parlarr.settings.sections.processing import VerifyConfig

type IssueCode = Literal[
    "missing", "bad_index", "empty_field", "translit_length", "low_similarity", "duplicate_run"
]
BLOCKING: frozenset[str] = frozenset({"missing", "bad_index", "empty_field", "translit_length"})


class VerifyIssue(CamelModel):
    index: int
    code: IssueCode
    message: str


class VerifyReport(CamelModel):
    cue_count: int
    issues: list[VerifyIssue]
    passed: bool  # no blocking issue (missing, bad_index, empty_field, translit_length)


def _letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalpha())


def source_similarity(a: str, b: str) -> float:
    """difflib ratio over casefolded letters only (str.isalpha), any script."""
    return difflib.SequenceMatcher(None, _letters(a), _letters(b), autojunk=False).ratio()


def _empty(cue: Cue) -> list[str]:
    """Names of the fields left empty. ``lit`` may be empty when no token contains a letter (as
    in ``translate.batch.validate_batch``) or when the cue is flagged ``needs_gloss``."""
    glossless = not cue.lit and bool(_letters("".join(cue.tokens)))
    return [
        name
        for name, blank in (
            ("tokens", not cue.tokens or any(not t.strip() for t in cue.tokens)),
            (
                "lit",
                any(not pair.gloss.strip() for pair in cue.lit)
                or (glossless and CueFlag.NEEDS_GLOSS not in cue.flags),
            ),
            ("natural", not cue.natural.strip()),
            ("translit", cue.translit is not None and any(not t.strip() for t in cue.translit)),
        )
        if blank
    ]


def _structure(cue: Cue) -> list[tuple[IssueCode, str]]:
    """Checks the Cue model already enforces on validation, repeated for cues that bypassed it
    (stored rows, model_construct), and the empty fields."""
    found: list[tuple[IssueCode, str]] = []
    bad = [pair.token for pair in cue.lit if not 0 <= pair.token < len(cue.tokens)]
    if bad:
        found.append(("bad_index", f"gloss token index {bad[0]} outside {len(cue.tokens)} tokens"))
    if cue.translit is not None and len(cue.translit) != len(cue.tokens):
        found.append(
            (
                "translit_length",
                f"{len(cue.translit)} transliterations for {len(cue.tokens)} tokens",
            )
        )
    empty = _empty(cue)
    if empty:
        found.append(("empty_field", "empty " + ", ".join(empty)))
    return found


def left_out(cue: Cue) -> list[str]:
    """The lines ``fill_in`` leaves out of ``cue``: "gloss" for an empty or missing gloss line,
    "transliteration" for a blank or misaligned transliteration."""
    empty = _empty(cue)
    misaligned = cue.translit is not None and len(cue.translit) != len(cue.tokens)
    return [
        line
        for line, gone in (
            ("gloss", "lit" in empty),
            ("transliteration", "translit" in empty or misaligned),
        )
        if gone
    ]


def fill_in(cue: Cue) -> Cue:
    """``cue`` with the lines ``left_out`` names removed (gloss line: ``lit`` [];
    transliteration: ``translit`` None) and the flag ``needs_gloss``, so the renderers show the
    source and the translation and the cue editor asks for the missing line. Empty tokens or an
    empty translation stay: verification still fails on them."""
    gone = left_out(cue)
    update: dict[str, Any] = {"flags": [*cue.flags, CueFlag.NEEDS_GLOSS.value]}
    if "gloss" in gone:
        update["lit"] = []
    if "transliteration" in gone:
        update["translit"] = None
    return cue.model_copy(update=update)


def verify(
    prepared: Sequence[PreparedLike], cues: Sequence[Cue], config: VerifyConfig
) -> VerifyReport:
    sources = {p.index: p.text for p in prepared}
    issues: list[VerifyIssue] = []
    seen: set[int] = set()
    for cue in cues:
        if cue.index not in sources:
            issues.append(VerifyIssue(index=cue.index, code="bad_index", message="no such cue"))
            continue
        seen.add(cue.index)
        for code, message in _structure(cue):
            issues.append(VerifyIssue(index=cue.index, code=code, message=message))
        source = sources[cue.index]
        if _letters(source):
            ratio = source_similarity(cue.source or " ".join(cue.tokens), source)
            if ratio < config.min_source_similarity:
                issues.append(
                    VerifyIssue(
                        index=cue.index,
                        code="low_similarity",
                        message=f"source similarity {ratio:.2f} < {config.min_source_similarity}",
                    )
                )
    issues += [
        VerifyIssue(index=i, code="missing", message="no translation")
        for i in sources
        if i not in seen
    ]
    issues += _duplicate_runs(sorted(cues, key=lambda c: c.index), sources, config)
    issues.sort(key=lambda issue: issue.index)
    return VerifyReport(
        cue_count=len(cues),
        issues=issues,
        passed=not any(issue.code in BLOCKING for issue in issues),
    )


def _duplicate_runs(
    cues: Sequence[Cue], sources: dict[int, str], config: VerifyConfig
) -> list[VerifyIssue]:
    """Runs of at least duplicate_run_length consecutive cues with one translation although their
    source lines differ (a model stuck in a loop; a line genuinely repeated is fine)."""
    issues = []
    start = 0
    for end in range(1, len(cues) + 1):
        if end < len(cues) and _same(cues[end].natural, cues[start].natural):
            continue
        run = cues[start:end]
        lines = {_letters(sources.get(c.index, "")) for c in run}
        if len(run) >= config.duplicate_run_length and len(lines) > 1:
            issues += [
                VerifyIssue(
                    index=c.index,
                    code="duplicate_run",
                    message=f"same translation as {len(run) - 1} neighbouring cues",
                )
                for c in run
            ]
        start = end
    return issues


def _same(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()

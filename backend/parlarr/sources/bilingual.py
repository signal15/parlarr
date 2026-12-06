"""Splitting bilingual subtitle tracks (spec lesson 3: one cue carries "zh\\Nfr")."""

from collections import Counter
from collections.abc import Sequence

from parlarr.core.languages import Language
from parlarr.core.models import SourceCue
from parlarr.core.scripts import Script, split_by_script
from parlarr.sources.langid import (
    PROFILED,
    SHARED_SCRIPTS,
    require_language,
    text_script,
    word_scores,
)

_CJK = frozenset({Script.HAN, Script.HIRAGANA, Script.KATAKANA})
# A track is bilingual when at least this share of its cues mixes the wanted language with
# another one; a few mixed cues (a sign, a song) leave the track alone.
MIN_MIXED_SHARE = 0.5


def _segments(text: str) -> list[str]:
    """The lines of a cue; a single line is split into script runs (Han and kana together)."""
    lines = [line for line in text.split("\n") if line.strip()]
    if len(lines) != 1:
        return lines
    runs: list[list[str]] = []  # [group name, text]
    for script, run in split_by_script(lines[0]):
        group = "cjk" if script in _CJK else script.value
        if runs and runs[-1][0] == group:
            runs[-1][1] += run
        else:
            runs.append([group, run])
    return [run.strip() for _, run in runs if run.strip()]


def _side(segment: str, target: Language) -> str | None:
    """``keep`` for the wanted language; the other language (a code, or a script name) when the
    segment shows evidence of one; None when it says nothing either way (a name in another
    script). Within a shared script only frequent words count as evidence, and only when the
    target has a word profile: distinctive letters alone (ä, ö) would mark Swedish lines as
    German, and an unprofiled language cannot be told from its neighbours, so a track in one is
    only split across scripts."""
    script = text_script(segment)
    if script is None:
        return None
    if script not in SHARED_SCRIPTS:
        return "keep" if script is target.script else script.value
    scores = word_scores(segment)
    if not scores:
        return "keep" if script is target.script else None
    best, count = scores.most_common(1)[0]
    if target.code not in PROFILED:
        return "keep" if script is target.script else best
    return "keep" if scores[target.code] == count else best


def split_bilingual(cues: Sequence[SourceCue], language: str) -> list[SourceCue] | None:
    """If cues mix two languages per cue (lines or script runs), keep the target part; None if
    not bilingual."""
    target = require_language(language)
    kept: list[tuple[SourceCue, list[str]]] = []
    others: Counter[str] = Counter()  # the other language of each mixed cue
    counted = 0
    for cue in cues:
        sides = [(segment, _side(segment, target)) for segment in _segments(cue.text)]
        if any(side is not None for _, side in sides):
            counted += 1
        keep = [segment for segment, side in sides if side == "keep"]
        if keep:
            others.update({side for _, side in sides if side not in (None, "keep")})
        kept.append((cue, keep))
    # A bilingual track pairs the target with one consistent second language; stray guesses
    # spread over several languages are noise, not a second track.
    mixed = others.most_common(1)[0][1] if others else 0
    if not counted or mixed / counted < MIN_MIXED_SHARE:
        return None
    out = [(cue, "\n".join(keep)) for cue, keep in kept if keep]
    return [
        SourceCue(index=i, start_ms=cue.start_ms, end_ms=cue.end_ms, text=text)
        for i, (cue, text) in enumerate(out)
    ]

"""Whisper words to subtitle cues by time (02-contracts.md section 6.6, D-A8).

Cue boundaries follow the subtitles; the words only refine timing and say what was heard, and
their agreement with the subtitle text is the cue's confidence.
"""

import heapq
from collections.abc import Sequence
from itertools import groupby

from parlarr.core.models import CamelModel, SourceCue, Transcript, Word
from parlarr.pipeline.segment import _join as join_words
from parlarr.pipeline.verify import _letters, source_similarity

# SequenceMatcher (autojunk off) turns cubic on long repetitive text (SEC-37: 8,000 words took
# about 40 s). No real cue holds more than a few hundred letters, so a cue whose letters differ
# is scored on its first and its last 200 letters (about 40 ms at worst), which keeps the score
# order-sensitive; the lower score counts.
# ponytail: a difference only in the middle of a cue over 400 letters is not measured, so such a
# cue gets _BOUNDED_MAX; a smarter bound only if real cues get longer.
_SCORED_LETTERS = 200
# Below 1.0 even after rounding to 4 places, so a cue whose letters differ always goes to fusion.
_BOUNDED_MAX = 0.9999


class AlignedCue(CamelModel):
    cue: SourceCue  # subtitle cue (boundaries kept)
    words: list[Word]
    whisper_text: str
    agreement: float  # 1.0 only for identical letters; else see _agreement


def _agreement(heard: str, text: str) -> float:
    """1.0 when the letters are identical (an O(n) check); otherwise the lower source_similarity
    of the first and of the last _SCORED_LETTERS letters, capped at _BOUNDED_MAX."""
    a, b = _letters(heard), _letters(text)
    if a == b:
        return 1.0
    n = _SCORED_LETTERS
    head = source_similarity(a[:n], b[:n])
    tail = source_similarity(a[-n:], b[-n:])
    return min(head, tail, _BOUNDED_MAX)


def transcript_words(transcript: Transcript) -> list[Word]:
    """Every word in time order; a segment without word timings counts as one word spanning the
    segment (as in ``segment_transcript``)."""
    words: list[Word] = []
    for segment in transcript.segments:
        if segment.words:
            words += [w for w in segment.words if w.text.strip()]
        elif segment.text.strip():
            words.append(Word(start_ms=segment.start_ms, end_ms=segment.end_ms, text=segment.text))
    return sorted(words, key=lambda w: (w.start_ms, w.end_ms))


def align(
    transcript: Transcript, cues: Sequence[SourceCue], *, max_offset_ms: int
) -> tuple[list[AlignedCue], list[Word]]:
    """Assign each word to the cue whose [start - max_offset, end + max_offset] contains the word
    midpoint (nearest cue centre on ties); return aligned cues and unmatched words.

    Among the cues whose window holds the midpoint, a cue that holds it inside its own span wins
    over one that holds it only in the margin, so the margin never steals words from the cue
    being spoken; the nearest centre breaks the remaining ties."""
    words = transcript_words(transcript)
    spaced = any(w.text[:1].isspace() for w in words)
    order = sorted(range(len(cues)), key=lambda k: cues[k].start_ms)
    mids = [(w.start_ms + w.end_ms) / 2 for w in words]
    owner: list[int | None] = [None] * len(words)
    # Sweep the midpoints in time order with a heap of the cues whose window has opened, keyed
    # by where it closes, so the cost does not grow with the longest cue (SEC-37).
    # ponytail: each word still scans every open window; only thousands of mutually overlapping
    # cues make that quadratic, and the stage runs this off the event loop.
    active: list[tuple[int, int]] = []
    opened = 0
    for n in sorted(range(len(words)), key=mids.__getitem__):
        mid = mids[n]
        while opened < len(order) and cues[order[opened]].start_ms - max_offset_ms <= mid:
            k = order[opened]
            heapq.heappush(active, (cues[k].end_ms + max_offset_ms, k))
            opened += 1
        while active and active[0][0] < mid:
            heapq.heappop(active)
        best: tuple[float, float, int] | None = None
        for _, k in active:
            cue = cues[k]
            outside = max(cue.start_ms - mid, mid - cue.end_ms, 0)
            key = (outside, abs(mid - (cue.start_ms + cue.end_ms) / 2), k)
            if best is None or key < best:
                best = key
        owner[n] = None if best is None else best[2]
    assigned: list[list[Word]] = [[] for _ in cues]
    unmatched: list[Word] = []
    for word, home in zip(words, owner, strict=True):
        if home is None:
            unmatched.append(word)
        else:
            assigned[home].append(word)
    aligned = []
    for cue, cue_words in zip(cues, assigned, strict=True):
        heard = join_words(cue_words, spaced)
        aligned.append(
            AlignedCue(
                cue=cue,
                words=cue_words,
                whisper_text=heard,
                agreement=round(_agreement(heard, cue.text), 4) if cue_words else 0.0,
            )
        )
    return aligned, unmatched


def unheard_runs(aligned: Sequence[AlignedCue]) -> list[list[SourceCue]]:
    """Every run of consecutive cues, in time order, that got no word, single cues included
    (issue #38 reports the long ones; a retry sends each run's stretch again)."""
    ordered = sorted(aligned, key=lambda a: (a.cue.start_ms, a.cue.end_ms))
    return [
        [a.cue for a in run]
        for heard, run in groupby(ordered, key=lambda a: bool(a.words))
        if not heard
    ]

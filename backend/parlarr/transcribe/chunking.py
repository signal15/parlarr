"""Split long audio for size-limited servers and stitch the chunk transcripts back together."""

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

from parlarr.core.models import Transcript, TranscriptSegment, Word


@dataclass(frozen=True)
class ChunkSpec:
    index: int
    start_ms: int
    end_ms: int


def plan_chunks(
    duration_ms: int, *, bytes_per_second: float, max_bytes: int | None, overlap_ms: int
) -> list[ChunkSpec]:
    """One chunk when max_bytes is None or the whole file fits; else equal chunks with overlap."""
    if max_bytes is None or duration_ms / 1000 * bytes_per_second <= max_bytes:
        return [ChunkSpec(0, 0, duration_ms)]
    longest_ms = math.floor(max_bytes / bytes_per_second * 1000)
    if longest_ms <= overlap_ms:
        raise ValueError(f"a {max_bytes} byte chunk cannot hold the {overlap_ms} ms overlap")
    count = math.ceil((duration_ms - overlap_ms) / (longest_ms - overlap_ms))
    step = (duration_ms - overlap_ms) / count
    return [
        ChunkSpec(
            k,
            round(k * step),
            duration_ms if k == count - 1 else round((k + 1) * step + overlap_ms),
        )
        for k in range(count)
    ]


def _with_words(seg: TranscriptSegment, words: list[Word]) -> TranscriptSegment:
    return seg.model_copy(
        update={
            "words": words,
            "start_ms": words[0].start_ms,
            "end_ms": max(words[-1].end_ms, words[0].start_ms),
            "text": "".join(w.text for w in words).strip(),
        }
    )


def _cut(seg: TranscriptSegment, lo: float, hi: float) -> TranscriptSegment | None:
    """The part of seg whose words (or, without words, whose start) lie in [lo, hi)."""
    if not seg.words:
        return seg if lo <= seg.start_ms < hi else None
    words = [w for w in seg.words if lo <= w.start_ms < hi]
    if not words:
        return None
    return seg if len(words) == len(seg.words) else _with_words(seg, words)


def merge_clip(transcript: Transcript, clip: Transcript, lo: float, hi: float) -> Transcript:
    """transcript plus the parts of clip's segments whose words start in [lo, hi) (see _cut),
    all in time order. A clip re-sent for an unheard stretch (issue #39) passes the hole of
    transcript around that stretch, so the words its padding repeats are not added twice."""
    kept = [s for seg in clip.segments if (s := _cut(seg, lo, hi)) is not None]
    if not kept:
        return transcript
    segments = sorted([*transcript.segments, *kept], key=lambda s: s.start_ms)
    return transcript.model_copy(update={"segments": segments})


def _cut_point(transcript: Transcript, lo: float, hi: float) -> float:
    """Where to cut the overlap [lo, hi): the middle of the widest silence between this chunk's
    words (segments without words count as one span) within a quarter overlap of the midpoint,
    so a word both chunks heard lies clearly on one side despite their timing jitter. The
    midpoint itself when speech fills that window."""
    mid, quarter = (lo + hi) / 2, (hi - lo) / 4
    w_lo, w_hi = mid - quarter, mid + quarter
    spans: list[tuple[float, float]] = []
    for seg in transcript.segments:
        spans += [(w.start_ms, w.end_ms) for w in seg.words] or [(seg.start_ms, seg.end_ms)]
    spans.sort()
    best, cut = 0.0, mid
    prev_end = -math.inf
    for start, end in [*spans, (math.inf, math.inf)]:
        a, b = max(prev_end, w_lo), min(start, w_hi)
        if b - a > best or (b - a == best > 0 and abs((a + b) / 2 - mid) < abs(cut - mid)):
            best, cut = b - a, (a + b) / 2
        prev_end = max(prev_end, end)
    return cut


def _norm(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _drop_repeat(before: list[TranscriptSegment], after: list[TranscriptSegment]) -> None:
    """Safety net for jitter larger than the chosen silence: drop the first word kept from the
    later chunk when it repeats the last word kept from the earlier one and starts before that
    word ends."""
    last = max((w for s in before for w in s.words), key=lambda w: w.start_ms, default=None)
    pairs = [(i, w) for i, s in enumerate(after) for w in s.words]
    if last is None or not pairs:
        return
    i, first = min(pairs, key=lambda p: p[1].start_ms)
    if first.start_ms < last.end_ms and _norm(first.text) == _norm(last.text):
        rest = [w for w in after[i].words if w is not first]
        if rest:
            after[i] = _with_words(after[i], rest)
        else:
            del after[i]


def _seam_bound(earlier: Transcript, later: Transcript, cut: float) -> float:
    """Upper bound for the earlier chunk at a seam: the cut, or just past the earlier chunk's
    first word at or after the cut when the later chunk's last word before the cut is the same
    word (equal text, overlapping times). Both chunks would otherwise drop that word, which
    happens when speech fills the window and the jitter straddles the midpoint cut."""
    after = [w for s in earlier.segments for w in s.words if w.start_ms >= cut]
    before = [w for s in later.segments for w in s.words if w.start_ms < cut]
    if not after or not before:
        return cut
    first = min(after, key=lambda w: w.start_ms)
    last = max(before, key=lambda w: w.start_ms)
    if (
        _norm(first.text) == _norm(last.text)
        and first.start_ms < last.end_ms
        and last.start_ms < first.end_ms
    ):
        return first.start_ms + 0.5  # times are whole ms: keeps exactly that word
    return cut


def stitch(parts: Sequence[tuple[ChunkSpec, Transcript]], *, overlap_ms: int) -> Transcript:
    """Cut each overlap at one point in a silence near its midpoint (see _cut_point): words of
    chunk k with start < cut, of chunk k+1 with start >= cut; segments split the same way. Two
    safety nets then handle jitter that straddles the cut: chunk k keeps a word that both chunks
    would otherwise drop (see _seam_bound), and a word kept twice loses its later copy (see
    _drop_repeat). Times in parts are already absolute."""
    ordered = sorted(parts, key=lambda p: p[0].index)
    # The real overlap between neighbours; overlap_ms is the planned value.
    cuts = [
        _cut_point(transcript, nxt.start_ms, cur.end_ms)
        for (cur, transcript), (nxt, _) in itertools.pairwise(ordered)
    ]
    los = [-math.inf, *cuts]
    his = [
        *(
            _seam_bound(earlier, later, cut)
            for cut, ((_, earlier), (_, later)) in zip(
                cuts, itertools.pairwise(ordered), strict=True
            )
        ),
        math.inf,
    ]
    kept = [
        [s for seg in transcript.segments if (s := _cut(seg, los[k], his[k])) is not None]
        for k, (_, transcript) in enumerate(ordered)
    ]
    for before, after in itertools.pairwise(kept):
        _drop_repeat(before, after)
    segments = sorted(itertools.chain.from_iterable(kept), key=lambda s: s.start_ms)
    language = next((t.language for _, t in ordered if t.language), None)
    return Transcript(
        language=language,
        duration_ms=ordered[-1][0].end_ms if ordered else None,
        segments=segments,
    )

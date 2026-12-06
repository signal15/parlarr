"""Synthetic timeline shared by the media generator and the mock servers.

See docs/design/04-testing.md section 6.1.

Copied verbatim from the doc, so every PR that adds it adds the identical file.
"""

from __future__ import annotations

from typing import Any

from tests.corpus import UNSPACED, lines

DURATION_MS = 60_000
CUE_COUNT = 28
FORCED = frozenset(k for k in range(CUE_COUNT) if k % 5 == 2)  # 6 cues: ratio 6/28 = 0.21 < 0.6


def cue_span(k: int) -> tuple[int, int]:
    """Cue k (0-based) of every synthetic track: 1.6 s long, one every 2 s, starting at 1 s."""
    start = 1_000 + 2_000 * k
    return start, start + 1_600


def script(language: str, count: int = CUE_COUNT) -> list[tuple[int, int, dict[str, Any]]]:
    """(start_ms, end_ms, corpus line) for cues 0..count-1.

    Cycles through the language's corpus lines.
    """
    corpus_lines = lines(language)
    return [(*cue_span(k), corpus_lines[k % len(corpus_lines)]) for k in range(count)]


def words(
    language: str, start_ms: int, end_ms: int, line: dict[str, Any]
) -> list[tuple[int, int, str]]:
    """Word timings for the mock whisper server.

    Whitespace words (tokens for unspaced scripts), spread evenly over the cue.
    """
    parts = list(line["tokens"]) if language in UNSPACED else line["text"].split()
    step = (end_ms - start_ms) // len(parts)
    return [(start_ms + i * step, start_ms + (i + 1) * step, part) for i, part in enumerate(parts)]

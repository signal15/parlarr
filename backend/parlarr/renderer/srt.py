"""Plain SubRip fallback for players that ignore ASS styling: per cue the source line, the
transliteration (when present), the glosses in ``lit`` order and the translation, uncoloured.
"""

from collections.abc import Sequence

from parlarr.core.models import Cue
from parlarr.renderer.ass import escape_text


def srt_time(ms: int) -> str:
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _plain(text: str) -> str:
    """Inert, single-line SRT text: players read ASS override blocks, backslash escapes and
    HTML-like tags in SRT too, so ``escape_text`` applies and U+2060 WORD JOINER after each "<"
    keeps it from opening a tag."""
    return " ".join(escape_text(text).replace("<", "<\u2060").split())


def render_srt(cues: Sequence[Cue]) -> str:
    blocks = []
    for number, cue in enumerate(cues, 1):
        lines = [
            cue.source or " ".join(cue.tokens),
            " ".join(cue.translit or ()),
            " ".join(pair.gloss for pair in cue.lit),
            cue.natural,
        ]
        # One line each, and no blank line inside a block (a blank line ends an SRT cue).
        text = "\n".join(flat for line in lines if (flat := _plain(line)))
        blocks.append(f"{number}\n{srt_time(cue.start_ms)} --> {srt_time(cue.end_ms)}\n{text}\n")
    return "\n".join(blocks)

"""Column layout: every source word is placed with ``\\pos`` and its literal gloss (and
transliteration) sits directly beneath it, as in the prototype mockup.

Each token is a column: line A the token, line B its transliteration (when the cue has one),
line C its glosses (the ``lit`` entries pointing at it, in ``lit`` order; a cue without any
glosses has no line C). A column is as wide as
its widest line, measured with fontTools in the exact font the player will use, plus
``column_gap_px``. Columns fill rows greedily up to the maximum width; rows are centred and
stacked upwards from line D (the natural translation) at ``margin_v``. Right-to-left languages
fill each row from the right, one word per event, so no player bidi reordering is involved.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from parlarr.core.languages import Language
from parlarr.core.models import Cue
from parlarr.core.scripts import dominant_script
from parlarr.renderer.ass import (
    PLAY_RES,
    ass_time,
    cues_have_rtl,
    direction_mark,
    escape_text,
    reads_rtl,
    script_header,
    tag_color,
)
from parlarr.renderer.fonts import ZERO_WIDTH, FontResolver, embed_fonts_section
from parlarr.renderer.style import token_color
from parlarr.settings.sections.output_style import OutputStyleSettings

BOX_PADDING = 16  # px of backing box around the text block


@dataclass(frozen=True)
class _Text:
    text: str  # escaped for ASS
    family: str
    width: float


@dataclass(frozen=True)
class _Line:
    size: int
    bold: bool
    italic: bool


class _Layout:
    """Measures text for one render and remembers which characters each font draws."""

    def __init__(self, style: OutputStyleSettings, language: Language, fonts: FontResolver):
        self.style, self.language, self.fonts = style, language, fonts
        self.used: dict[tuple[str, bool, bool], set[str]] = {}
        self.rtl = False  # the script holds right-to-left text (Encoding -1)

    def mark(self, rtl: bool) -> str:
        """The ``direction_mark`` that starts a line of an event in a right-to-left script
        (a token's punctuation sits on its reading side), else ""."""
        return direction_mark(rtl) if self.rtl else ""

    def text(self, raw: str, line: _Line) -> _Text:
        """``raw`` escaped, with a \\fn switch before every run in a fallback font."""
        text = escape_text(raw)
        family = self.fonts.family_for(self.language, dominant_script(text) or self.language.script)
        runs = self.fonts.runs(text, family, bold=line.bold, italic=line.italic) or [(family, "")]
        for run_family, run in runs:
            self.used.setdefault((run_family, line.bold, line.italic), set()).update(run)
        width = self.fonts.measure(text, family, line.size, bold=line.bold, italic=line.italic)
        rendered = runs[0][1] + "".join(f"{{\\fn{f}}}{run}" for f, run in runs[1:])
        return _Text(rendered, runs[0][0], width)

    def tags(self, x: float, y: int, text: _Text, line: _Line, color: str) -> str:
        return (
            f"{{\\an2\\pos({round(x)},{y})\\q2\\fn{text.family}\\fs{line.size}"
            f"\\b{int(line.bold)}\\i{int(line.italic)}\\c{tag_color(color)}}}"
        )


def _wrap_words(layout: _Layout, text: str, line: _Line, max_width: float) -> list[_Text]:
    """Greedy word wrap of line D. A word wider than ``max_width`` (unspaced Chinese, Japanese
    or Thai text, for one) breaks between characters, never before a zero-width mark, since
    every event sets ``\\q2`` and the player does not wrap."""
    lines: list[tuple[str, _Text]] = []
    for word in text.split():
        if lines:
            joined = f"{lines[-1][0]} {word}"
            measured = layout.text(joined, line)
            if measured.width <= max_width:
                lines[-1] = (joined, measured)
                continue
        measured = layout.text(word, line)
        if measured.width > max_width:
            piece = ""
            for char in word:
                breakable = piece and unicodedata.category(char) not in ZERO_WIDTH
                if breakable and layout.text(piece + char, line).width > max_width:
                    lines.append((piece, layout.text(piece, line)))
                    piece = ""
                piece += char
            word, measured = piece, layout.text(piece, line)
        lines.append((word, measured))
    return [measured for _, measured in lines]


def _wrap_columns(widths: Sequence[float], gap: int, max_width: float) -> list[list[int]]:
    """Greedy: column indexes per row, each row at most ``max_width`` wide (gaps between)."""
    rows: list[list[int]] = []
    row_width = 0.0
    for index, width in enumerate(widths):
        if rows and row_width + gap + width <= max_width:
            rows[-1].append(index)
            row_width += gap + width
        else:
            rows.append([index])
            row_width = width
    return rows


def _cue_events(
    cue: Cue, layout: _Layout, max_width: float, bottom: int
) -> tuple[list[tuple[int, str]], int]:
    """(layer, text) of every event of one cue whose natural line ends at ``bottom``, and the
    top of the block (backing box included)."""
    style = layout.style
    lines = [_Line(style.source_size, style.source_bold, False)]
    sources: list[Sequence[str]] = [cue.tokens]
    if cue.translit:
        lines.append(_Line(style.translit_size, False, False))
        sources.append(cue.translit)
    if cue.lit:  # a cue without glosses (needs_gloss) has no gloss line or its height
        lines.append(_Line(style.gloss_size, False, style.gloss_italic))
        sources.append(
            [" ".join(p.gloss for p in cue.lit if p.token == i) for i in range(len(cue.tokens))]
        )
    columns = [
        [
            layout.text(source[i], line) if source[i] else None
            for source, line in zip(sources, lines, strict=True)
        ]
        for i in range(len(cue.tokens))
    ]
    widths = [max((t.width for t in column if t), default=0.0) for column in columns]
    natural_line = _Line(style.natural_size, False, False)
    natural = _wrap_words(layout, cue.natural, natural_line, max_width)

    gap, center = style.column_gap_px, PLAY_RES[0] / 2
    y = bottom - style.natural_size * len(natural)  # bottom of the last column row
    row_height = sum(line.size for line in lines)
    events: list[tuple[int, str]] = []
    rows = _wrap_columns(widths, gap, max_width)
    block_width = max((t.width for t in natural), default=0.0)
    for row in reversed(rows):
        row_width = sum(widths[i] for i in row) + gap * (len(row) - 1)
        block_width = max(block_width, row_width)
        edge = center + row_width / 2 if layout.language.rtl else center - row_width / 2
        step = -1 if layout.language.rtl else 1
        row_events = []
        for i in row:
            x = edge + step * widths[i] / 2
            edge += step * (widths[i] + gap)
            line_bottom = y - row_height
            for j, (text, line) in enumerate(zip(columns[i], lines, strict=True)):
                line_bottom += line.size
                if text:
                    tags = layout.tags(x, line_bottom, text, line, token_color(style.palette, i))
                    line_rtl = layout.language.rtl if j == 0 else reads_rtl(sources[j][i])
                    row_events.append((1, tags + layout.mark(line_rtl) + text.text))
        events[:0] = row_events
        y -= row_height + style.row_gap_px
    if natural:
        first = layout.tags(center, bottom, natural[0], natural_line, style.natural_color)
        mark = layout.mark(reads_rtl(cue.natural))
        rest = "".join(f"\\N{{\\fn{t.family}}}{mark}{t.text}" for t in natural[1:])
        events.append((1, first + mark + natural[0].text + rest))
    texts = [t for column in columns for t in column if t] + natural
    top = y + style.row_gap_px  # top of the first row
    if style.backing_box and texts:
        left = round(center - block_width / 2) - BOX_PADDING
        width = PLAY_RES[0] - 2 * left
        height = bottom - top + 2 * BOX_PADDING
        alpha = round((1 - style.backing_opacity) * 255)
        # libass drops an event whose font it cannot find, drawings included, so the box names
        # a font the cue already uses (and an embedded subset covers).
        events.insert(
            0,
            (
                0,
                f"{{\\an7\\pos({left},{top - BOX_PADDING})\\fn{texts[-1].family}\\p1\\bord0"
                f"\\shad0\\c{tag_color(style.outline_color)}\\1a&H{alpha:02X}&}}"
                f"m 0 0 l {width} 0 {width} {height} 0 {height}",
            ),
        )
    return events, top - BOX_PADDING if style.backing_box and texts else top


def render_column(
    cues: Sequence[Cue],
    style: OutputStyleSettings,
    *,
    language: Language,
    fonts: FontResolver,
    title: str | None = None,
) -> str:
    """The column-layout ``.ass`` script for ``cues``, a pure function of its arguments.

    CPU-bound (fontTools measurement and subsetting): async callers run it in
    ``asyncio.to_thread``. Raises LookupError when ``fonts`` cannot find even the default family.
    """
    layout = _Layout(style, language, fonts)
    layout.rtl = language.rtl or cues_have_rtl(cues)  # punctuation sides, RTL natural lines
    max_width = min(PLAY_RES[0] * style.max_width_pct / 100, PLAY_RES[0] - 2 * style.margin_h)
    body = []
    # \pos turns off libass collision handling, so a cue that overlaps cues already placed
    # (embedded and sidecar sources may overlap) is stacked above their blocks by hand.
    placed: list[tuple[int, int, int]] = []  # (start_ms, end_ms, top) of every cue so far
    for cue in cues:
        start, end = ass_time(cue.start_ms), ass_time(cue.end_ms)
        tops = [t for s, e, t in placed if s < cue.end_ms and cue.start_ms < e]
        bottom = min(tops) - style.row_gap_px if tops else PLAY_RES[1] - style.margin_v
        if style.backing_box and tops:
            bottom -= BOX_PADDING
        cue_events, top = _cue_events(cue, layout, max_width, bottom)
        placed.append((cue.start_ms, cue.end_ms, top))
        for layer, text in cue_events:
            body.append(f"Dialogue: {layer},{start},{end},Learn,,0,0,0,,{text}\n")
    fonts_section = embed_fonts_section(fonts.subsets(layout.used)) if style.embed_fonts else ""
    # The backing box is drawn per cue (layer 0), so the style itself keeps a plain outline.
    header_style = style.model_copy(update={"backing_box": False})
    header = script_header(header_style, title=title, fonts_section=fonts_section, rtl=layout.rtl)
    return header + "".join(body)

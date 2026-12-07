"""Inline layout (port of the prototype's ``make_ass.py``): one Dialogue per cue, each line
centred, every source word coloured and its glosses and transliteration in the same colour.

Lines top to bottom: A source, B transliteration (when the cue has one), C literal glosses in
source order (when the cue has any), D natural translation.
"""

from collections.abc import Sequence

from parlarr.core.languages import Language
from parlarr.core.models import Cue
from parlarr.core.scripts import Script, dominant_script
from parlarr.renderer.ass import (
    STYLE_FONT,
    ass_time,
    cues_have_rtl,
    direction_mark,
    escape_text,
    reads_rtl,
    script_header,
    tag_color,
)
from parlarr.renderer.fonts import DEFAULT_FAMILY, FontResolver, embed_fonts_section
from parlarr.renderer.style import token_color
from parlarr.settings.sections.output_style import OutputStyleSettings

# Scripts written without spaces between words.
UNSPACED_SCRIPTS = frozenset(
    {
        Script.HAN,
        Script.HIRAGANA,
        Script.KATAKANA,
        Script.THAI,
        Script.LAO,
        Script.KHMER,
        Script.MYANMAR,
    }
)


class _Fonts:
    """Font switches of one render: the family each line resolves to, ``\\fn`` before every run
    in a fallback font, and the characters drawn in each font (for ``[Fonts]``)."""

    def __init__(self, fonts: FontResolver, language: Language, *, embed: bool) -> None:
        self.fonts, self.language = fonts, language
        self.used: dict[tuple[str, bool, bool], set[str]] = {}
        self.current = self.line = STYLE_FONT
        # Latin, Cyrillic and Greek lines keep the style font, except when fonts are embedded
        # and the style font is not installed: it could not be embedded, and libass drops an
        # event whose font it cannot load, so those lines take the column renderer's
        # DEFAULT_FAMILY, which is embedded with them.
        missing = fonts.font_file(STYLE_FONT) is None
        swap = embed and missing and fonts.font_file(DEFAULT_FAMILY) is not None
        self.latin = DEFAULT_FAMILY if swap else STYLE_FONT

    def switch(self, text: str) -> str:
        """A \\fn tag to the family of ``text`` (``self.latin`` for Latin, Cyrillic and Greek
        unless overridden), or "" when that family is already in effect. Letterless text takes
        the cue language's script, as in the column renderer, so a language override covers it."""
        script = dominant_script(text) or self.language.script
        family = self.fonts.family_for(self.language, script, default=self.latin)
        tag = "" if family == self.current else "\\fn" + family
        self.line, self.current = family, family
        return tag

    def words(
        self, words: Sequence[tuple[str | None, str]], sep: str, *, bold: bool, italic: bool
    ) -> str:
        """(colour, word) pairs joined by ``sep``, each word in its colour (None: no colour tag)
        and in the family of
        the line (set by ``switch``); characters that family lacks are named in the fallback
        font, as the column renderer does (libass never falls back to embedded fonts)."""
        out = []
        for i, (color, word) in enumerate(words):
            text = escape_text(word) + (sep if i < len(words) - 1 else "")
            tags = "\\c" + tag_color(color) if color else ""
            runs = self.fonts.runs(text, self.line, bold=bold, italic=italic)
            for family, run in runs or [(self.line, "")]:
                self.used.setdefault((family, bold, italic), set()).update(run)
                if family != self.current:
                    tags, self.current = tags + "\\fn" + family, family
                out.append(("{" + tags + "}" if tags else "") + run)
                tags = ""
        return "".join(out)


def _by_index(palette: Sequence[str], words: Sequence[str]) -> list[tuple[str | None, str]]:
    return [(token_color(palette, i), word) for i, word in enumerate(words)]


def render_inline(
    cues: Sequence[Cue],
    style: OutputStyleSettings,
    *,
    language: Language,
    fonts: FontResolver,
    title: str | None = None,
) -> str:
    """The inline-layout ``.ass`` script for ``cues``, a pure function of its arguments.

    ``fonts`` resolves the family of every line (``output_style.fonts`` overrides) and, when
    ``embed_fonts`` is on, supplies the font subsets for the ``[Fonts]`` section.
    """
    palette = style.palette
    sep = " " if style.space_unspaced_scripts or language.script not in UNSPACED_SCRIPTS else ""
    bold = int(style.source_bold)
    state = _Fonts(fonts, language, embed=style.embed_fonts)
    # Words stay in reading order: libass reorders each line (per-word colours follow the
    # glyphs). With right-to-left text the header lets it pick each line's direction, and a
    # mark at the start of every line fixes that direction (see ``direction_mark``).
    rtl = language.rtl or cues_have_rtl(cues)

    def mark(line_rtl: bool) -> str:
        return direction_mark(line_rtl) if rtl else ""

    body = []
    for cue in cues:
        state.current = STYLE_FONT  # each Dialogue starts in the Learn style's font
        tag = state.switch("".join(cue.tokens))
        lines = [
            ("{" + tag + "}" if tag else "")
            + mark(language.rtl)
            + state.words(_by_index(palette, cue.tokens), sep, bold=style.source_bold, italic=False)
        ]
        if cue.translit:
            tag = state.switch("".join(cue.translit))
            lines.append(
                f"{{\\fs{style.translit_size}\\b0{tag}}}"
                + mark(False)
                + state.words(_by_index(palette, cue.translit), " ", bold=False, italic=False)
            )
        if cue.lit:  # a cue without glosses (needs_gloss) has no line C
            tag = state.switch("".join(pair.gloss for pair in cue.lit))
            glosses: list[tuple[str | None, str]] = [
                (token_color(palette, pair.token), pair.gloss) for pair in cue.lit
            ]
            lines.append(
                f"{{\\fs{style.gloss_size}\\i{int(style.gloss_italic)}\\b0{tag}}}"
                + mark(reads_rtl("".join(pair.gloss for pair in cue.lit)))
                + state.words(glosses, " ", bold=False, italic=style.gloss_italic)
                + f"{{\\i0\\b{bold}\\fs{style.source_size}}}"
            )
        tag = state.switch(cue.natural)
        lines.append(
            f"{{\\c{tag_color(style.natural_color)}\\fs{style.natural_size}\\b0{tag}}}"
            + mark(reads_rtl(cue.natural))
            + state.words([(None, cue.natural)], "", bold=False, italic=False)
        )
        text = "\\N".join(lines)
        body.append(
            f"Dialogue: 0,{ass_time(cue.start_ms)},{ass_time(cue.end_ms)},Learn,,0,0,0,,{text}\n"
        )
    fonts_section = embed_fonts_section(fonts.subsets(state.used)) if style.embed_fonts else ""
    return script_header(style, title=title, fonts_section=fonts_section, rtl=rtl) + "".join(body)

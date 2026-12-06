"""Advanced SubStation Alpha basics shared by the inline and column renderers: the script header,
times, colours and escaping (port of the prototype's ``make_ass.py`` header and helpers).
"""

from collections.abc import Iterable

from parlarr.core.models import Cue
from parlarr.core.scripts import dominant_script, is_rtl, script_of
from parlarr.settings.sections.output_style import OutputStyleSettings

# C0 and C1 control characters and DEL. libass stops reading a line, and its file reader the
# whole script, at a NUL, so none of these may reach an ASS file.
_CONTROL_TO_SPACE = dict.fromkeys((*range(0x20), *range(0x7F, 0xA0)), " ")

PLAY_RES: tuple[int, int] = (1920, 1080)

STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
    "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
    "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
)
EVENT_FORMAT = "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
STYLE_FONT = "Arial"  # the prototype's Learn style; non-Latin lines switch with \fn
SHADOW_ALPHA = 0x96  # the prototype's BackColour (shadow) transparency


def ass_time(ms: int) -> str:
    """Milliseconds -> "H:MM:SS.cc", truncated to centiseconds like the prototype."""
    return f"{ms // 3_600_000}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}"


def _bgr(rgb: str) -> str:
    value = rgb.removeprefix("#").upper()
    if len(value) != 6:
        raise ValueError(f"expected #RRGGBB, got {rgb!r}")
    return value[4:6] + value[2:4] + value[0:2]


def ass_color(rgb: str, alpha: int = 0) -> str:
    """Convert "#RRGGBB" to "&HAABBGGRR" (style colours; alpha 0 is opaque)."""
    return f"&H{alpha:02X}{_bgr(rgb)}"


def tag_color(rgb: str) -> str:
    """Convert "#RRGGBB" to "&HBBGGRR&" (override tags)."""
    return f"&H{_bgr(rgb)}&"


def escape_text(text: str) -> str:
    """Make text inert for libass: no override blocks, no ``\\N``-style escapes, one line, no
    control characters (each becomes a space).

    A backslash keeps its glyph but is followed by U+2060 WORD JOINER, so the character after it
    is never read as an escape.
    """
    text = text.replace("\\", "\\\u2060").replace("{", "(").replace("}", ")")
    return " ".join(text.splitlines()).translate(_CONTROL_TO_SPACE)


def _num(value: float) -> str:
    return f"{value:g}"


def has_rtl(texts: Iterable[str]) -> bool:
    """True when any of ``texts`` holds a right-to-left letter (Arabic, Hebrew)."""
    return any(is_rtl(s) for text in texts for s in map(script_of, text) if s is not None)


def cues_have_rtl(cues: Iterable[Cue]) -> bool:
    """True when any line of any cue (token, transliteration, gloss, natural translation) holds a
    right-to-left letter."""
    return has_rtl(
        text
        for cue in cues
        for text in (*cue.tokens, *(cue.translit or ()), *(p.gloss for p in cue.lit), cue.natural)
    )


def reads_rtl(text: str) -> bool:
    """True when the dominant script of ``text`` is right to left."""
    script = dominant_script(text)
    return script is not None and is_rtl(script)


def direction_mark(rtl: bool) -> str:
    """U+200F RIGHT-TO-LEFT MARK or U+200E LEFT-TO-RIGHT MARK. Under Encoding -1 libass takes the
    base direction of each line from its first strong character, so a renderer starts every
    line with one of these invisible strong characters: a Hebrew line A that opens with a Latin
    name, or a French line that opens with a Hebrew word, keeps its own direction. The mark is
    written outside the font runs, so font resolution, measurement and subsetting never see it.
    """
    return "\u200f" if rtl else "\u200e"


def script_header(
    style: OutputStyleSettings, *, title: str | None, fonts_section: str = "", rtl: bool = False
) -> str:
    """[Script Info], the ``Learn`` style and the [Events] format line.

    ``fonts_section`` is a complete ``[Fonts]`` section (ending in a blank line) or "".
    ``rtl`` (the script holds right-to-left text) sets the style's Encoding to -1, which makes
    libass detect the base direction of every line (``\\N`` paragraph) from its first strong
    character (the renderers start every line with a ``direction_mark``); with the
    prototype's Encoding 1 every line is laid out left to right, so an Arabic or Hebrew line A
    reads backwards. Scripts without right-to-left text keep 1, the value
    VSFilter-style renderers expect.
    """
    border, shadow = style.outline, style.shadow
    if style.backing_box:
        # BorderStyle 4 (libass 0.17+): one box per event in the back colour, padded by Shadow,
        # with no glyph shadow. BorderStyle 3 drew a box per glyph run (every colour change) and
        # per line, plus a shadow box, and libass stacked the alphas where they overlapped: the
        # seams between words and lines and the shadow offset rendered at about 0.55 for
        # opacity 0.3 (issue #135). Outline 0 and Shadow = the outline setting give the same
        # padding as BorderStyle 3 and no glyph outline, so the whole box is backing_opacity.
        # Renderers without BorderStyle 4 (VSFilter, libass < 0.17) draw no box, only that
        # translucent shadow.
        border_style = 4
        alpha = round((1 - style.backing_opacity) * 255)
        outline = back = ass_color(style.outline_color, alpha)
        border, shadow = 0, style.outline
    else:
        border_style = 1
        outline = ass_color(style.outline_color)
        back = ass_color(style.outline_color, SHADOW_ALPHA)
    primary = ass_color(style.natural_color)
    fields = [
        "Learn",
        STYLE_FONT,
        str(style.source_size),
        primary,
        primary,
        outline,
        back,
        str(int(style.source_bold)),
        "0,0,0,100,100,0,0",
        str(border_style),
        _num(border),
        _num(shadow),
        "2",
        str(style.margin_h),
        str(style.margin_h),
        str(style.margin_v),
        "-1" if rtl else "1",
    ]
    info = ["[Script Info]"]
    if title:
        info.append("Title: " + " ".join(title.splitlines()))
    info += [
        "ScriptType: v4.00+",
        f"PlayResX: {PLAY_RES[0]}",
        f"PlayResY: {PLAY_RES[1]}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        STYLE_FORMAT,
        "Style: " + ",".join(fields),
        "",
    ]
    return "\n".join(info) + "\n" + fonts_section + "[Events]\n" + EVENT_FORMAT + "\n"

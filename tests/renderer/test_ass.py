import pytest

from parlarr.renderer.ass import (
    PLAY_RES,
    ass_color,
    ass_time,
    escape_text,
    has_rtl,
    script_header,
    tag_color,
)
from parlarr.settings.sections.output_style import OutputStyleSettings

# The prototype's make_ass.py header, byte for byte.
PROTOTYPE_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Learn,Arial,58,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,3.5,1.5,2,80,80,50,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""  # noqa: E501 (the prototype header, verbatim)


@pytest.mark.parametrize(
    ("ms", "expected"),
    [
        pytest.param(0, "0:00:00.00", id="zero"),
        pytest.param(62_345, "0:01:02.34", id="truncated-not-rounded"),
        pytest.param(3_599_999, "0:59:59.99", id="before-hour"),
        pytest.param(36_000_010, "10:00:00.01", id="ten-hours"),
    ],
)
def test_ass_time(ms: int, expected: str) -> None:
    assert ass_time(ms) == expected


def test_colours_are_bgr() -> None:
    assert ass_color("#D78205") == "&H000582D7"
    assert ass_color("#123456", 0x96) == "&H96563412"
    assert tag_color("#d78205") == "&H0582D7&"
    with pytest.raises(ValueError, match="RRGGBB"):
        tag_color("#FFF")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("{\\b1}gras", "(\\\u2060b1)gras", id="override-block"),
        pytest.param("a\\Nb", "a\\\u2060Nb", id="line-break-escape"),
        pytest.param("x}y{z", "x)y(z", id="braces"),
        pytest.param("deux\nlignes\r\nici", "deux lignes ici", id="newlines"),
        pytest.param("a\x00b\tc\x7fd\x9fe", "a b c d e", id="control-characters"),
        pytest.param("Salut !", "Salut !", id="plain"),
    ],
)
def test_escape_text(text: str, expected: str) -> None:
    assert escape_text(text) == expected


def test_script_header_defaults_match_the_prototype() -> None:
    assert script_header(OutputStyleSettings(), title=None) == PROTOTYPE_HEADER
    assert PLAY_RES == (1920, 1080)


def test_script_header_rtl_lets_libass_detect_each_line_direction() -> None:
    """Issue #118: Encoding -1 makes libass pick the base direction of every line; the
    prototype's 1 lays an Arabic or Hebrew line out left to right (it reads backwards)."""
    rtl = script_header(OutputStyleSettings(), title=None, rtl=True)
    assert rtl == PROTOTYPE_HEADER.replace(",80,80,50,1\n", ",80,80,50,-1\n")
    assert rtl != PROTOTYPE_HEADER


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        pytest.param(["Bonjour", "Привет", "今日", "123 ?"], False, id="ltr-only"),
        pytest.param(["Bonjour", "שלום"], True, id="hebrew"),
        pytest.param(["سلام"], True, id="arabic"),
        pytest.param([], False, id="empty"),
    ],
)
def test_has_rtl(texts: list[str], expected: bool) -> None:
    assert has_rtl(texts) is expected


def test_script_header_title_and_fonts_section() -> None:
    header = script_header(
        OutputStyleSettings(), title="Invented Film\n(2021)", fonts_section="[Fonts]\nx\n\n"
    )
    assert header.startswith("[Script Info]\nTitle: Invented Film (2021)\nScriptType")
    assert "\n\n[Fonts]\nx\n\n[Events]\n" in header


def test_script_header_follows_style_settings() -> None:
    style = OutputStyleSettings(
        source_size=64,
        source_bold=False,
        natural_color="#FFFFEE",
        outline_color="#101010",
        outline=2.0,
        shadow=0,
        margin_v=70,
        margin_h=40,
    )
    (line,) = [x for x in script_header(style, title=None).splitlines() if x.startswith("Style:")]
    assert line == (
        "Style: Learn,Arial,64,&H00EEFFFF,&H00EEFFFF,&H00101010,&H96101010,"
        "0,0,0,0,100,100,0,0,1,2,0,2,40,40,70,1"
    )


def test_script_header_backing_box_uses_opaque_box() -> None:
    style = OutputStyleSettings(backing_box=True, backing_opacity=0.6)
    (line,) = [x for x in script_header(style, title=None).splitlines() if x.startswith("Style:")]
    fields = line.split(",")
    assert fields[5] == fields[6] == "&H66000000"  # outline and back colour, 40 % transparent
    assert fields[15] == "4"  # BorderStyle 4: one box per event (issue #135)

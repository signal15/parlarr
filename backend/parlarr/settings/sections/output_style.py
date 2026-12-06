"""Settings section ``output_style``: layout mode, word palette, sizes and outline of the rendered
subtitles (docs/design/01-architecture.md section 6.2). Sizes are PlayRes 1920x1080 units.
"""

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, JsonValue, StringConstraints

from parlarr.core.models import CamelModel

NAME = "output_style"
TITLE = "Output style"
TAB = "output_style"
ORDER = 10

type LayoutMode = Literal["inline", "column", "both"]

# Colour-blind-safe default (brief D13): neighbouring words stay distinct in normal vision and
# under protan, deutan and tritan simulation, every colour is readable on dark video with the
# black outline, and saturated enough not to wash out on bright scenes. The order matters: it is
# the only cyclic order of these eight colours that passes, and it puts the light lime last, so
# cues of fewer than eight words never use it (tests/renderer/test_palette.py enforces all of it).
DEFAULT_PALETTE: tuple[str, ...] = (
    "#7D91E4",  # periwinkle
    "#D78205",  # amber
    "#00B1F9",  # sky blue
    "#FE632A",  # vermilion
    "#B975FF",  # violet
    "#1DAD00",  # green
    "#FF4BC1",  # hot pink
    "#55FF00",  # lime
)

type HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
# Font families end up in ASS override tags (\fn<family>), so they may not contain braces,
# backslashes, commas or control characters.
type FontFamily = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[^{}\\,\x00-\x1f\x7f]{1,100}$")
]
type FontKey = Annotated[str, StringConstraints(pattern=r"^(?:[a-z]{2,3}|[A-Z][a-z]+)$")]

# Fieldsets of the Output & Style tab (x-group, 01-architecture.md section 6.1).
_COLOURS: dict[str, JsonValue] = {"x-group": "Colours"}
_COLOUR: dict[str, JsonValue] = {"x-widget": "colour", **_COLOURS}
_TEXT: dict[str, JsonValue] = {"x-group": "Text"}
_BOX: dict[str, JsonValue] = {"x-group": "Position and box"}
_IF_BOX: dict[str, JsonValue] = {"field": "backingBox", "equals": True}
_FONTS: dict[str, JsonValue] = {"x-group": "Fonts"}
_COLUMN: dict[str, JsonValue] = {"x-group": "Column layout"}


class OutputStyleSettings(CamelModel):
    model_config = ConfigDict(extra="ignore")

    layout: LayoutMode = Field("inline", description="Inline lines, word columns, or both files.")
    palette: list[HexColor] = Field(
        default_factory=lambda: list(DEFAULT_PALETTE),
        min_length=2,
        max_length=16,
        description="Word colours; each word and its gloss share a colour.",
        json_schema_extra={"x-widget": "palette", **_COLOURS},
    )
    natural_color: HexColor = Field(
        "#FFFFFF", description="Colour of the translation line.", json_schema_extra=_COLOUR
    )
    outline_color: HexColor = Field("#000000", json_schema_extra=_COLOUR)
    source_size: int = Field(58, ge=10, le=200, json_schema_extra={"x-unit": "px", **_TEXT})
    translit_size: int = Field(40, ge=10, le=200, json_schema_extra={"x-unit": "px", **_TEXT})
    gloss_size: int = Field(42, ge=10, le=200, json_schema_extra={"x-unit": "px", **_TEXT})
    natural_size: int = Field(46, ge=10, le=200, json_schema_extra={"x-unit": "px", **_TEXT})
    source_bold: bool = Field(True, json_schema_extra=_TEXT)
    gloss_italic: bool = Field(True, json_schema_extra=_TEXT)
    outline: float = Field(3.5, ge=0, le=20, json_schema_extra={"x-unit": "px", **_TEXT})
    shadow: float = Field(1.5, ge=0, le=20, json_schema_extra={"x-unit": "px", **_TEXT})
    backing_box: bool = Field(
        False, description="Draw a translucent box behind the text.", json_schema_extra=_BOX
    )
    backing_opacity: float = Field(
        0.6,
        ge=0.0,
        le=1.0,
        json_schema_extra={"x-show-if": _IF_BOX, **_BOX},
    )
    margin_v: int = Field(50, ge=0, le=1080, json_schema_extra={"x-unit": "px", **_BOX})
    margin_h: int = Field(80, ge=0, le=960, json_schema_extra={"x-unit": "px", **_BOX})
    max_width_pct: int = Field(
        90,
        ge=50,
        le=100,
        description="Column-row wrap width.",
        json_schema_extra={"x-unit": "%", **_BOX},
    )
    space_unspaced_scripts: bool = Field(
        True,
        description="Put spaces between the words of Chinese, Japanese, Thai, Lao, Khmer and "
        "Burmese text so each coloured word stands apart.",
        json_schema_extra=_TEXT,
    )
    fonts: dict[FontKey, FontFamily] = Field(
        default_factory=dict,
        description="Font family per language code (e.g. he) or script (e.g. Arabic); the "
        "bundled Noto fonts are used otherwise.",
        json_schema_extra={"x-widget": "font-map", **_FONTS},
    )
    embed_fonts: bool = Field(
        False,
        description="Embed the used characters of each font in the .ass file, for players "
        "that do not have the fonts.",
        json_schema_extra=_FONTS,
    )
    column_gap_px: int = Field(
        28,
        ge=0,
        le=400,
        description="Space between word columns in column layout.",
        json_schema_extra={"x-unit": "px", **_COLUMN},
    )
    row_gap_px: int = Field(
        12,
        ge=0,
        le=400,
        description="Space between wrapped rows in column layout.",
        json_schema_extra={"x-unit": "px", **_COLUMN},
    )


MODEL = OutputStyleSettings

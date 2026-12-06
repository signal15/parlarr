"""Issue #135: the inline backing box renders at exactly ``backing_opacity`` whatever the shadow.

Under BorderStyle 3 libass drew the shadow as a second box (back colour, offset by Shadow) under
the outline box, and a separate padded box for every glyph run (each coloured word) and line, so
the overlaps stacked the alphas: opacity 0.3 rendered as about 0.55 there. The inline style now
uses BorderStyle 4, one box per event. The libass render tests run where ffmpeg has libass (CI,
Docker) and skip on Homebrew's ffmpeg.
"""

from collections import Counter
from collections.abc import AsyncIterator, Sequence
from itertools import batched
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core import ffmpeg
from parlarr.core.languages import get_language
from parlarr.renderer.ass import script_header
from parlarr.renderer.column import render_column
from parlarr.renderer.fonts import FontResolver
from parlarr.renderer.inline import render_inline
from parlarr.renderer.preview import SAMPLE_CUES, render_preview
from parlarr.settings.sections.output_style import OutputStyleSettings
from tests.helpers import TESTS_DIR, Golden
from tests.plugins.app import SetupDone, make_client

NO_FONTS = FontResolver([], {})
# Style line fields (STYLE_FORMAT): OutlineColour, BackColour, BorderStyle, Outline, Shadow.
OUTLINE_COLOUR, BACK_COLOUR, BORDER_STYLE, OUTLINE, SHADOW = 5, 6, 15, 16, 17


def style_fields(ass_text: str) -> list[str]:
    (line,) = [x for x in ass_text.splitlines() if x.startswith("Style:")]
    return line.removeprefix("Style: ").split(",")


def inline_sample(style: OutputStyleSettings) -> str:
    french = get_language("fr")
    assert french is not None
    return render_inline(SAMPLE_CUES["Latin"], style, language=french, fonts=NO_FONTS)


# --- the Style line ----------------------------------------------------------------------------


@pytest.mark.parametrize("shadow", [0, 1.5, 6])
def test_backing_box_style_is_one_box_per_event(shadow: float) -> None:
    """BorderStyle 4: one box in BackColour padded by Shadow (the outline setting, the padding
    BorderStyle 3 had), no glyph outline, and the shadow setting has no effect."""
    style = OutputStyleSettings(backing_box=True, backing_opacity=0.3, shadow=shadow, outline=2.5)
    fields = style_fields(script_header(style, title=None))
    assert fields[BORDER_STYLE] == "4"
    assert fields[OUTLINE_COLOUR] == fields[BACK_COLOUR] == "&HB2000000"  # 70 % transparent
    assert (fields[OUTLINE], fields[SHADOW]) == ("0", "2.5")


def test_without_backing_box_the_outline_and_shadow_settings_are_kept() -> None:
    fields = style_fields(script_header(OutputStyleSettings(shadow=2.5, outline=3), title=None))
    assert (fields[BORDER_STYLE], fields[OUTLINE], fields[SHADOW]) == ("1", "3", "2.5")


def test_inline_render_with_backing_box_has_one_box_per_event() -> None:
    fields = style_fields(inline_sample(OutputStyleSettings(backing_box=True, shadow=1.5)))
    assert (fields[BORDER_STYLE], fields[OUTLINE], fields[SHADOW]) == ("4", "0", "3.5")


def test_column_layout_keeps_its_drawn_box_and_text_shadow() -> None:
    """The column layout draws its box per cue (``\\shad0``) and keeps a plain outline style, so
    the text shadow there stays as set."""
    french = get_language("fr")
    assert french is not None
    style = OutputStyleSettings(backing_box=True, shadow=1.5)
    fonts = FontResolver([TESTS_DIR / "fixtures" / "fonts"], {})  # the committed OFL test fonts
    text = render_column(SAMPLE_CUES["Latin"], style, language=french, fonts=fonts)
    fields = style_fields(text)
    assert (fields[BORDER_STYLE], fields[SHADOW]) == ("1", "1.5")
    assert "\\p1\\bord0\\shad0" in text


def test_inline_golden_backing_box(golden: Golden) -> None:
    """Deliberate snapshot of the inline backing-box header: BorderStyle 4, Outline 0, Shadow
    3.5 (the outline setting as box padding)."""
    style = OutputStyleSettings(backing_box=True, backing_opacity=0.6, shadow=1.5)
    golden.check(inline_sample(style).encode("utf-8-sig"), "inline/fr_acd_box.ass")


# --- the preview endpoint ----------------------------------------------------------------------


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.mark.anyio
async def test_preview_endpoint_renders_one_box_per_event(
    app: FastAPI, client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the Style page preview hands to libass: the unsaved style with the box on."""
    scripts: list[str] = []

    async def fake_run(
        args: Sequence[str], *, timeout: float, cwd: str | None = None
    ) -> ffmpeg.RunResult:
        scripts.append((Path(str(cwd)) / "preview.ass").read_text(encoding="utf-8"))
        Path(args[-1]).write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return ffmpeg.RunResult(b"", b"")

    monkeypatch.setattr(ffmpeg, "run", fake_run)
    app.state.ffmpeg = ffmpeg.FfmpegCapabilities(
        version="7.1",
        has_libass=True,
        subtitle_encoders=frozenset(),
        subtitle_decoders=frozenset(),
        filters=frozenset({"ass", "subtitles"}),
    )
    style = {"backingBox": True, "backingOpacity": 0.3, "shadow": 1.5}
    response = await client.post(
        "/api/v1/style/preview", json={"style": style, "layout": "inline", "language": "fr"}
    )
    assert response.status_code == 200
    (script,) = scripts
    fields = style_fields(script)
    assert (fields[BORDER_STYLE], fields[BACK_COLOUR]) == ("4", "&HB2000000")
    assert (fields[OUTLINE], fields[SHADOW]) == ("0", "3.5")


# --- libass: the measured box opacity ----------------------------------------------------------


async def box_levels(tmp_path: Path, style: OutputStyleSettings) -> tuple[float, float]:
    """Render the inline sample with ``render_preview`` (neutral grey frame) and measure the black
    box on the grey pixels (coloured glyphs are not grey; white glyphs are lighter than the box).
    Returns the box opacity, 1 - box level / background level from the most common levels, and
    the number of pixels clearly darker than the box as a share of the box area: where boxes
    overlap (seams between words or lines, a shadow box) their alphas stack."""
    png = await render_preview(inline_sample(style), out_png=tmp_path / "frame.png")
    result = await ffmpeg.run(
        [ffmpeg.FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(png)]
        + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        timeout=60,
    )
    levels = Counter(g for r, g, b in batched(result.stdout, 3, strict=True) if r == g == b)
    background = levels.most_common(1)[0][0]
    # The box is the largest area clearly darker than the frame.
    box = max((v for v in levels if v < background - 4), key=lambda v: levels[v])
    assert levels[box] > 20_000, levels.most_common(5)  # a box, not anti-aliasing
    darker = sum(n for v, n in levels.items() if v < box - 4)
    return 1 - box / background, darker / levels[box]


@pytest.mark.libass
@pytest.mark.integration
@pytest.mark.anyio
@pytest.mark.parametrize("opacity", [0.3, 0.6])
@pytest.mark.parametrize("shadow", [0, 1.5])
async def test_libass_box_is_one_box_at_backing_opacity(
    tmp_path: Path, opacity: float, shadow: float
) -> None:
    """Measured on the rendered frame with libass 0.17: BorderStyle 3 with shadow 1.5 gave 0.55
    for 0.3 and 0.87 for 0.6. At shadow 0 its main fill measured 0.32, but the seams between
    words and lines (as many pixels as 20 % of that fill) rendered at 0.55. BorderStyle 4 draws one
    box with no darker pixels."""
    style = OutputStyleSettings(backing_box=True, backing_opacity=opacity, shadow=shadow)
    measured, darker_share = await box_levels(tmp_path, style)
    assert measured == pytest.approx(opacity, abs=0.04)
    assert darker_share < 0.01

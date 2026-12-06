"""Brief D13: the default palette keeps neighbouring words apart for colour-blind viewers, stays
readable on dark video with the black outline, and does not wash out on bright scenes.

The thresholds sit about 10 % below what the shipped default achieves, or at the D13 criterion
where its margin is smaller (achieved values in the comments). The tritan neighbour threshold
equals the criterion with a margin of only 0.7: a small change to the colour-vision maths in
parlarr.renderer.style (or in the palette editor's copy of it) could flip that test.
"""

import itertools
import math

import pytest

from parlarr.renderer.style import (
    CvdKind,
    Lab,
    adjacent_min_distance,
    ciede2000,
    contrast_ratio,
    simulate_cvd,
    srgb_to_lab,
)
from parlarr.settings.sections.output_style import DEFAULT_PALETTE, OutputStyleSettings

# D13 criterion (1): cyclic neighbours more than 25 apart in every kind of vision. The palette
# editor warns below the same 25 (frontend palette.tsx, MIN_ADJACENT_DISTANCE).
ADJACENT_MIN: dict[CvdKind | None, float] = {
    None: 40.0,  # achieved 45.4, vermilion -> violet
    "protan": 47.0,  # 52.9, sky blue -> vermilion
    "deutan": 36.0,  # 40.1, green -> hot pink
    "tritan": 25.0,  # 25.7, lime -> periwinkle (the last-to-first pair)
}
# D13 criterion (2), WCAG AAA for normal text: every colour against the black outline (7.03).
MIN_CONTRAST = 7.0
# D13 criterion (3): saturated enough not to read as white or grey (46.7, periwinkle).
MIN_CHROMA = 45.0
# D13 criterion (4): typical bright scenes. The colour and the background are both simulated.
BRIGHT_BACKGROUNDS = {
    "white": "#FFFFFF",
    "sky": "#CFE3F2",
    "snow": "#EEF2F5",
    "sand": "#E3CFA0",
    "skin": "#EBC2A3",
    "foliage": "#B5CC8E",
    "warm": "#FFF4C2",
    "grey": "#C8C8C8",
}
BRIGHT_MIN: dict[CvdKind | None, float] = {
    None: 20.0,  # achieved 20.2, lime on foliage
    "protan": 15.0,  # 16.1, green on foliage
    "deutan": 15.0,  # 15.1, lime on sand
    "tritan": 16.0,  # 18.3, lime on sky
}
# D13 criterion (5): any two colours, not only neighbours, in normal vision (16.2).
ALL_PAIRS_MIN = 15.0

KINDS: list[CvdKind | None] = [None, "protan", "deutan", "tritan"]


def seen(color: str, kind: CvdKind | None) -> Lab:
    return srgb_to_lab(simulate_cvd(color, kind) if kind else color)


def distance(a: str, b: str, kind: CvdKind | None = None) -> float:
    return ciede2000(seen(a, kind), seen(b, kind))


@pytest.mark.parametrize("kind", KINDS)
def test_palette_colorblind_safe_adjacent_distance(kind: CvdKind | None) -> None:
    assert adjacent_min_distance(DEFAULT_PALETTE, kind) > ADJACENT_MIN[kind]


def test_palette_colours_contrast_with_the_outline() -> None:
    outline = OutputStyleSettings().outline_color
    assert outline == "#000000"
    assert min(contrast_ratio(c, outline) for c in DEFAULT_PALETTE) >= MIN_CONTRAST


def test_palette_colours_are_saturated() -> None:
    chroma = {c: math.hypot(*srgb_to_lab(c)[1:]) for c in DEFAULT_PALETTE}
    assert min(chroma.values()) >= MIN_CHROMA, chroma


@pytest.mark.parametrize("kind", KINDS)
def test_palette_stands_out_on_bright_backgrounds(kind: CvdKind | None) -> None:
    worst = min(
        (distance(c, bg, kind), c, name)
        for c in DEFAULT_PALETTE
        for name, bg in BRIGHT_BACKGROUNDS.items()
    )
    assert worst[0] >= BRIGHT_MIN[kind], worst


def test_palette_all_pairs_distinct() -> None:
    worst = min((distance(a, b), a, b) for a, b in itertools.combinations(DEFAULT_PALETTE, 2))
    assert worst[0] >= ALL_PAIRS_MIN, worst


def test_palette_has_eight_distinct_colours() -> None:
    assert len(DEFAULT_PALETTE) == len(set(DEFAULT_PALETTE)) == 8


def test_palette_lightest_colour_comes_last() -> None:
    # The light lime is the weakest colour on bright scenes; last in the cycle, it appears only in
    # cues of eight or more words.
    lightness = [srgb_to_lab(c)[0] for c in DEFAULT_PALETTE]
    assert lightness.index(max(lightness)) == len(DEFAULT_PALETTE) - 1

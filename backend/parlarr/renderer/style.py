"""Word palettes and the colour science behind the colour-blind-safe default (brief D13).

Distances are CIEDE2000 in CIELAB (D65). Colour-vision deficiency is simulated with the
Machado, Oliveira and Fernandes (2009) matrices at severity 1.0, applied in linear sRGB; the
simulated colour is clipped to [0, 1] and rounded to 8-bit ``#RRGGBB`` before it is compared.
Contrast is the WCAG 2.x contrast ratio.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from parlarr.settings.sections.output_style import DEFAULT_PALETTE

type CvdKind = Literal["protan", "deutan", "tritan"]
type Lab = tuple[float, float, float]


@dataclass(frozen=True)
class PalettePreset:
    id: str
    name: str
    colors: tuple[str, ...]  # "#RRGGBB"
    colorblind_safe: bool


PRESETS: tuple[PalettePreset, ...] = (
    PalettePreset("parlarr", "Parlarr (colour-blind safe)", DEFAULT_PALETTE, True),
)


def token_color(palette: Sequence[str], token_index: int) -> str:
    return palette[token_index % len(palette)]


def _rgb(color: str) -> tuple[float, float, float]:
    """Convert "#RRGGBB" to sRGB components in 0..1."""
    value = color.removeprefix("#")
    if len(value) != 6:
        raise ValueError(f"expected #RRGGBB, got {color!r}")
    r, g, b = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return r, g, b


def _hex(r: float, g: float, b: float) -> str:
    return "#" + "".join(f"{round(min(max(c, 0.0), 1.0) * 255):02X}" for c in (r, g, b))


def _linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gamma(c: float) -> float:
    c = min(max(c, 0.0), 1.0)
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def srgb_to_lab(rgb: str) -> Lab:
    r, g, b = (_linear(c) for c in _rgb(rgb))
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > (6 / 29) ** 3 else t / (3 * (6 / 29) ** 2) + 4 / 29

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def ciede2000(lab1: Lab, lab2: Lab) -> float:
    """CIEDE2000 colour difference (Sharma, Wu and Dalal 2005), kL = kC = kH = 1."""
    l1, a1, b1 = lab1
    l2, a2, b2 = lab2
    c_bar = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = 0.5 * (1 - math.sqrt(c_bar**7 / (c_bar**7 + 25**7)))
    a1p, a2p = a1 * (1 + g), a2 * (1 + g)
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if c1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if c2p else 0.0

    d_lp = l2 - l1
    d_cp = c2p - c1p
    if c1p * c2p == 0:
        d_hp = 0.0
    elif abs(h2p - h1p) <= 180:
        d_hp = h2p - h1p
    else:
        d_hp = h2p - h1p - 360 if h2p > h1p else h2p - h1p + 360
    d_big_hp = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(d_hp / 2))

    l_bar = (l1 + l2) / 2
    c_bar_p = (c1p + c2p) / 2
    if c1p * c2p == 0:
        h_bar = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        h_bar = (h1p + h2p) / 2
    else:
        h_bar = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    t = (
        1
        - 0.17 * math.cos(math.radians(h_bar - 30))
        + 0.24 * math.cos(math.radians(2 * h_bar))
        + 0.32 * math.cos(math.radians(3 * h_bar + 6))
        - 0.20 * math.cos(math.radians(4 * h_bar - 63))
    )
    d_theta = 30 * math.exp(-(((h_bar - 275) / 25) ** 2))
    r_c = 2 * math.sqrt(c_bar_p**7 / (c_bar_p**7 + 25**7))
    s_l = 1 + 0.015 * (l_bar - 50) ** 2 / math.sqrt(20 + (l_bar - 50) ** 2)
    s_c = 1 + 0.045 * c_bar_p
    s_h = 1 + 0.015 * c_bar_p * t
    r_t = -math.sin(math.radians(2 * d_theta)) * r_c
    return math.sqrt(
        (d_lp / s_l) ** 2
        + (d_cp / s_c) ** 2
        + (d_big_hp / s_h) ** 2
        + r_t * (d_cp / s_c) * (d_big_hp / s_h)
    )


# Machado et al. 2009, severity 1.0, for linear RGB.
_CVD: dict[str, tuple[tuple[float, float, float], ...]] = {
    "protan": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deutan": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
    "tritan": (
        (1.255528, -0.076749, -0.178779),
        (-0.078411, 0.930809, 0.147602),
        (0.004733, 0.691367, 0.303900),
    ),
}


def simulate_cvd(rgb: str, kind: CvdKind) -> str:
    linear = [_linear(c) for c in _rgb(rgb)]
    r, g, b = (_gamma(sum(m * c for m, c in zip(row, linear, strict=True))) for row in _CVD[kind])
    return _hex(r, g, b)


def adjacent_min_distance(colors: Sequence[str], kind: CvdKind | None = None) -> float:
    """Smallest CIEDE2000 distance between cyclic neighbours (the palette repeats along a line)."""
    seen = [simulate_cvd(c, kind) if kind else c for c in colors]
    labs = [srgb_to_lab(c) for c in seen]
    return min(ciede2000(labs[i], labs[(i + 1) % len(labs)]) for i in range(len(labs)))


def _luminance(color: str) -> float:
    r, g, b = (_linear(c) for c in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)

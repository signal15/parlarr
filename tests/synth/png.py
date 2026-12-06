"""Generated demo artwork (docs/design/04-testing.md section 12.1, D-T13).

Posters (500x750) and fanart (1280x720) as PNG, written with the standard library only: a
two-colour gradient derived from a hash of the title, a simple fish-like shape and the title in
``font8x8`` capitals. Never a real poster (brief D18). Same title, same bytes.
"""

from __future__ import annotations

import colorsys
import hashlib
import math
import struct
import zlib

from tests.synth.font8x8 import FONT8X8_BASIC, wrap

POSTER = (500, 750)
FANART = (1280, 720)

Rgb = tuple[int, int, int]


def encode(width: int, height: int, rows: list[bytearray]) -> bytes:
    """An 8-bit RGB PNG from ``height`` rows of ``3 * width`` bytes."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _rgb(h: float, s: float, v: float) -> Rgb:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return round(r * 255), round(g * 255), round(b * 255)


def colours(title: str) -> tuple[Rgb, Rgb, Rgb]:
    """Gradient top, gradient bottom and ink colour, all derived from the title."""
    digest = hashlib.sha256(title.encode()).digest()
    hue = digest[0] / 256
    shift = 0.08 + digest[1] / 256 * 0.25
    return _rgb(hue, 0.55, 0.62), _rgb(hue + shift, 0.75, 0.16), _rgb(hue + 0.5, 0.18, 0.96)


def _fill(rows: list[bytearray], y: int, x0: float, x1: float, colour: Rgb) -> None:
    if not 0 <= y < len(rows):
        return
    width = len(rows[y]) // 3
    a, b = max(0, round(x0)), min(width, round(x1))
    if b > a:
        rows[y][3 * a : 3 * b] = bytes(colour) * (b - a)


def _fish(
    rows: list[bytearray], cx: float, cy: float, rx: float, colour: Rgb, eye: Rgb | None
) -> None:
    """An elliptic body, a forked tail to the right and a square eye (none when ``eye`` is None)."""
    ry = rx * 0.55
    tail, spread = rx * 0.75, ry * 0.95
    apex = cx + rx * 0.75
    for y in range(round(cy - ry), round(cy + ry) + 1):
        dy = abs(y - cy)
        half = rx * math.sqrt(max(0.0, 1 - (dy / ry) ** 2))
        _fill(rows, y, cx - half, cx + half, colour)
        if dy <= spread:
            _fill(rows, y, apex + tail * dy / spread, apex + tail, colour)
    if eye is None:
        return
    size = max(4, round(rx * 0.12))
    ex, ey = cx - rx * 0.5, cy - ry * 0.3
    for y in range(round(ey), round(ey) + size):
        _fill(rows, y, ex, ex + size, eye)


def _text(rows: list[bytearray], text: str, top: int, scale: int, colour: Rgb) -> int:
    """Centred, wrapped capitals; returns the y below the last line."""
    width = len(rows[0]) // 3
    margin = width // 12
    max_chars = max(1, (width - 2 * margin) // (8 * scale))
    y = top
    for line in wrap(text.upper(), max_chars):
        left = (width - 8 * scale * len(line)) // 2
        for i, char in enumerate(line):
            glyph = FONT8X8_BASIC.get(char, FONT8X8_BASIC["?"])
            for gy, bits in enumerate(glyph):
                for gx in range(8):
                    if bits >> gx & 1:
                        x = left + (8 * i + gx) * scale
                        for dy in range(scale):
                            _fill(rows, y + gy * scale + dy, x, x + scale, colour)
        y += 10 * scale
    return y


def artwork(title: str, width: int, height: int) -> bytes:
    top, bottom, ink = colours(title)
    rows = []
    for y in range(height):
        t = y / max(1, height - 1)
        colour = bytes(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True))
        rows.append(bytearray(colour * width))
    if height > width:  # poster: fish above the title
        _fish(rows, width * 0.45, height * 0.34, width * 0.3, ink, bottom)
        _text(rows, title, round(height * 0.6), max(2, width // 100), ink)
    else:  # fanart: a muted, eyeless fish low on the right, clear of the title hero's metadata
        r, g, b = (round(a * 0.35 + c * 0.65) for a, c in zip(ink, top, strict=True))
        _fish(rows, width * 0.8, height * 0.55, width * 0.14, (r, g, b), None)
        _text(rows, title, round(height * 0.72), max(2, height // 160), ink)
    return encode(width, height, rows)


def poster(title: str) -> bytes:
    return artwork(title, *POSTER)


def fanart(title: str) -> bytes:
    return artwork(title, *FANART)

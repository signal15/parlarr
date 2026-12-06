"""The public-domain 8x8 ASCII bitmap font ``font8x8_basic`` and a text rasteriser.

The glyph table is font8x8_basic by Daniel Hepper (public domain), derived from the IBM PC
BIOS font: one glyph per printable ASCII character (U+0020..U+007E), eight row bytes each, the
least significant bit being the leftmost pixel. Used for OCR fixtures because Homebrew's
ffmpeg has no ``drawtext`` filter (docs/design/04-testing.md section 6.3, D-T13).
"""

from __future__ import annotations

_GLYPHS = bytes.fromhex(
    "0000000000000000 183c3c1818001800 3636000000000000 36367f367f363600"  # space ! " #
    " 0c3e031e301f0c00 006333180c666300 1c361c6e3b336e00 0606030000000000"  # $ % & '
    " 180c0606060c1800 060c1818180c0600 00663cff3c660000 000c0c3f0c0c0000"  # ( ) * +
    " 00000000000c0c06 0000003f00000000 00000000000c0c00 6030180c06030100"  # , - . /
    " 3e63737b6f673e00 0c0e0c0c0c0c3f00 1e33301c06333f00 1e33301c30331e00"  # 0 1 2 3
    " 383c36337f307800 3f031f3030331e00 1c06031f33331e00 3f3330180c0c0c00"  # 4 5 6 7
    " 1e33331e33331e00 1e33333e30180e00 000c0c00000c0c00 000c0c00000c0c06"  # 8 9 : ;
    " 180c0603060c1800 00003f00003f0000 060c1830180c0600 1e3330180c000c00"  # < = > ?
    " 3e637b7b7b031e00 0c1e33333f333300 3f66663e66663f00 3c66030303663c00"  # @ A B C
    " 1f36666666361f00 7f46161e16467f00 7f46161e16060f00 3c66030373667c00"  # D E F G
    " 3333333f33333300 1e0c0c0c0c0c1e00 7830303033331e00 6766361e36666700"  # H I J K
    " 0f06060646667f00 63777f7f6b636300 63676f7b73636300 1c36636363361c00"  # L M N O
    " 3f66663e06060f00 1e3333333b1e3800 3f66663e36666700 1e33070e38331e00"  # P Q R S
    " 3f2d0c0c0c0c1e00 3333333333333f00 33333333331e0c00 6363636b7f776300"  # T U V W
    " 6363361c1c366300 3333331e0c0c1e00 7f6331184c667f00 1e06060606061e00"  # X Y Z [
    " 03060c1830604000 1e18181818181e00 081c366300000000 00000000000000ff"  # \ ] ^ _
    " 0c0c180000000000 00001e303e336e00 0706063e66663b00 00001e3303331e00"  # ` a b c
    " 3830303e33336e00 00001e333f031e00 1c36060f06060f00 00006e33333e301f"  # d e f g
    " 0706366e66666700 0c000e0c0c0c1e00 300030303033331e 070666361e366700"  # h i j k
    " 0e0c0c0c0c0c1e00 0000337f7f6b6300 00001f3333333300 00001e3333331e00"  # l m n o
    " 00003b66663e060f 00006e33333e3078 00003b6e66060f00 00003e031e301f00"  # p q r s
    " 080c3e0c0c2c1800 0000333333336e00 00003333331e0c00 0000636b7f7f3600"  # t u v w
    " 0000631c1c1c6300 00003333333e301f 00003f190c263f00 380c0c070c0c3800"  # x y z {
    " 1818180018181800 070c0c380c0c0700 6e3b000000000000"  # | } ~
)
FONT8X8_BASIC: dict[str, bytes] = {chr(32 + i): _GLYPHS[8 * i : 8 * i + 8] for i in range(95)}
SCALE = 4
PAD = 4


def _line_bitmap(text: str) -> list[bytearray]:
    width = 8 * SCALE * len(text)
    rows = [bytearray(width) for _ in range(8 * SCALE)]
    for i, char in enumerate(text):
        glyph = FONT8X8_BASIC.get(char, FONT8X8_BASIC["?"])
        for gy, bits in enumerate(glyph):
            for gx in range(8):
                if bits >> gx & 1:
                    for dy in range(SCALE):
                        row = rows[gy * SCALE + dy]
                        start = (i * 8 + gx) * SCALE
                        row[start : start + SCALE] = b"\x01" * SCALE
    return rows


def wrap(text: str, max_chars: int) -> list[str]:
    """Greedy word wrap; a word longer than ``max_chars`` gets a line of its own."""
    lines: list[str] = []
    for word in text.split():
        if lines and len(lines[-1]) + 1 + len(word) <= max_chars:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def text_bitmap(text: str, max_width: int) -> list[bytes]:
    """Rows of palette indices (1 = ink, 0 = transparent) for ``text`` in upper case.

    Each font pixel becomes a SCALE x SCALE block, lines are wrapped to fit ``max_width``,
    centred, and the ink is dilated by one pixel so tesseract reads it reliably.
    """
    max_chars = max(1, (max_width - 2 * PAD) // (8 * SCALE))
    lines = [_line_bitmap(line) for line in wrap(text.upper(), max_chars)]
    width = max(len(rows[0]) for rows in lines) + 2 * PAD
    canvas = [bytearray(width) for _ in range(PAD)]
    for rows in lines:
        for row in rows:
            left = (width - len(row)) // 2
            canvas.append(bytearray(left) + row + bytearray(width - left - len(row)))
        canvas.extend(bytearray(width) for _ in range(2 * PAD))  # line spacing and bottom margin
    # One-pixel dilation: a pixel is ink when it or one of its eight neighbours is ink.
    height = len(canvas)
    out = []
    for y in range(height):
        near = [canvas[yy] for yy in range(max(0, y - 1), min(height, y + 2))]
        merged = bytearray(width)
        for row in near:
            for x in range(width):
                if row[x] or (x and row[x - 1]) or (x + 1 < width and row[x + 1]):
                    merged[x] = 1
        out.append(bytes(merged))
    return out

"""Minimal PGS (``.sup``) writer for synthetic image subtitles (docs/design/04-testing.md 6.3).

One display set per cue (PCS, WDS, PDS, ODS, END) and one clearing set at the cue end.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from pathlib import Path

from tests.synth.font8x8 import text_bitmap

PCS, WDS, PDS, ODS, END = 0x16, 0x17, 0x14, 0x15, 0x80


def seg(kind: int, pts: int, payload: bytes) -> bytes:
    return b"PG" + struct.pack(">IIBH", pts, 0, kind, len(payload)) + payload


def rle(rows: Sequence[bytes]) -> bytes:
    """PGS run-length encoding: a literal byte for colours != 0 with runs < 3, ``00`` + flags
    and length (+ colour) otherwise, ``00 00`` at each line end."""
    out = bytearray()
    for row in rows:
        x = 0
        while x < len(row):
            colour = row[x]
            run = 1
            while x + run < len(row) and row[x + run] == colour and run < 16383:
                run += 1
            if colour and run < 3:
                out += bytes([colour]) * run
            else:
                flags = (0x40 if run >= 64 else 0) | (0x80 if colour else 0)
                out += b"\x00"
                out += struct.pack(">H", (flags << 8) | run) if run >= 64 else bytes([flags | run])
                if colour:
                    out.append(colour)
            x += run
        out += b"\x00\x00"
    return bytes(out)


def display_set(
    start_ms: int, end_ms: int, rows: Sequence[bytes], vw: int = 320, vh: int = 180, comp: int = 0
) -> bytes:
    w, h = len(rows[0]), len(rows)
    x, y = (vw - w) // 2, vh - h - 10
    pts, pte = start_ms * 90, end_ms * 90
    pcs = struct.pack(">HHBHBBBB", vw, vh, 0x10, comp, 0x80, 0, 0, 1) + struct.pack(
        ">HBBHH", 0, 0, 0, x, y
    )
    wds = struct.pack(">B", 1) + struct.pack(">BHHHH", 0, x, y, w, h)
    pds = struct.pack(">BB", 0, 0) + bytes([1, 235, 128, 128, 255]) + bytes([0, 16, 128, 128, 0])
    data = rle(rows)
    ods = (
        struct.pack(">HBB", 0, 0, 0xC0)
        + (len(data) + 4).to_bytes(3, "big")
        + struct.pack(">HH", w, h)
        + data
    )
    out = seg(PCS, pts, pcs) + seg(WDS, pts, wds) + seg(PDS, pts, pds) + seg(ODS, pts, ods)
    out += seg(END, pts, b"")
    clear = struct.pack(">HHBHBBBB", vw, vh, 0x10, comp + 1, 0x00, 0, 0, 0)
    return out + seg(PCS, pte, clear) + seg(WDS, pte, wds) + seg(END, pte, b"")


def write_sup(
    path: Path, cues: Sequence[tuple[int, int, str]], vw: int = 320, vh: int = 180
) -> None:
    """Write ``(start_ms, end_ms, text)`` cues as bitmap text into a ``.sup`` file."""
    data = b"".join(
        display_set(start, end, text_bitmap(text, vw), vw, vh, comp=2 * i)
        for i, (start, end, text) in enumerate(cues)
    )
    path.write_bytes(data)

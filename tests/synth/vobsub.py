"""VobSub (``.idx`` + ``.sub``) sidecar built from a muxed ``dvd_subtitle`` stream.

ffmpeg has no VobSub muxer, so the packets are read with ffprobe and wrapped in 2048-byte
MPEG-PS packs by hand (docs/design/04-testing.md section 6.3 step 5).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

PACK = 2048
# MPEG-2 pack header: start code, SCR 0, mux rate 0x0189C3 (about 10 Mb/s), no stuffing.
PACK_HEADER = bytes.fromhex("000001ba 440004000401 0189c3 f8")
SUBSTREAM = 0x20


def _ffprobe(video: Path, stream: int, *entries: str) -> dict[str, Any]:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            str(stream),
            *entries,
            "-show_data",
            "-of",
            "json",
            str(video),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout
    data: dict[str, Any] = json.loads(out)
    return data


def _hexdump(dump: str) -> bytes:
    """Bytes of an ffprobe ``-show_data`` dump ("00000000: 0011 2233 ...  ascii")."""
    return bytes.fromhex(
        "".join("".join(line[10:50].split()) for line in dump.splitlines() if line.strip())
    )


def _pts(pts: int) -> bytes:
    return bytes(
        [
            0x21 | (pts >> 29 & 0x0E),
            pts >> 22 & 0xFF,
            (pts >> 14 & 0xFE) | 1,
            pts >> 7 & 0xFF,
            (pts << 1 & 0xFE) | 1,
        ]
    )


def _packs(spu: bytes, pts: int) -> bytes:
    out = bytearray()
    first = True
    while spu or first:
        header = b"\x81\x80\x05" + _pts(pts) if first else b"\x81\x00\x00"
        room = PACK - len(PACK_HEADER) - 6 - len(header) - 1 - 6  # keep room for a padding packet
        chunk, spu = spu[:room], spu[room:]
        body = header + bytes([SUBSTREAM]) + chunk
        pes = b"\x00\x00\x01\xbd" + len(body).to_bytes(2, "big") + body
        pad = PACK - len(PACK_HEADER) - len(pes) - 6
        out += PACK_HEADER + pes + b"\x00\x00\x01\xbe" + pad.to_bytes(2, "big") + b"\xff" * pad
        first = False
    return bytes(out)


def write_pair(video: Path, stream: int, idx: Path, sub: Path, language: str) -> None:
    """Write the ``dvd_subtitle`` stream ``stream`` of ``video`` as ``idx`` + ``sub``."""
    extradata = _hexdump(_ffprobe(video, stream, "-show_streams")["streams"][0]["extradata"])
    lines = ["# VobSub index file, v7 (do not modify this line!)"]
    lines += [line for line in extradata.decode().splitlines() if line.strip()]
    lines += ["", f"id: {language}, index: 0"]
    data = bytearray()
    for packet in _ffprobe(video, stream, "-show_packets")["packets"]:
        ms = round(float(packet["pts_time"]) * 1000)
        h, rest = divmod(ms, 3_600_000)
        m, rest = divmod(rest, 60_000)
        s, rest = divmod(rest, 1000)
        lines.append(f"timestamp: {h:02d}:{m:02d}:{s:02d}:{rest:03d}, filepos: {len(data):09x}")
        data += _packs(_hexdump(packet["data"]), ms * 90)
    idx.write_text("\n".join(lines) + "\n", encoding="ascii")
    sub.write_bytes(bytes(data))

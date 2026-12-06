#!/usr/bin/env python3
"""Fail if the repository contains video or audio files, or subtitles outside the fixture dirs.

Brief D18: no copyrighted media or film-derived subtitle text in the repo. Checks every file git
would commit (tracked plus untracked, minus ignored ones). Video and audio are found by
extension and, for files without a known text extension (or text-named files with NUL bytes),
by magic bytes. Subtitle files are allowed only under tests/fixtures/ and docs/examples/. Raster
images (a film frame or poster is one) are allowed only under RASTER_DIRS and in Playwright
snapshot directories (``*-snapshots/`` under e2e/), whether they are found by extension or, under
another name, by magic bytes. Film frames may live only in website/img/frames/, and every file there
needs an entry in its rights file, website/img/frames/CREDITS.md (one ``## `` section per frame
with every field of RIGHTS_FIELDS; ``Files`` lists the frame's files in backticks).

Usage: check_no_media.py [REPO_ROOT]     (stdlib only, so CI can run it without installing)
"""

import re
import subprocess
import sys
from pathlib import Path

VIDEO = {
    ".3g2", ".3gp", ".asf", ".avi", ".divx", ".f4v", ".flv", ".h264", ".h265", ".hevc", ".ivf",
    ".m2ts", ".m2v", ".m4v", ".mk3d", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mxf", ".ogm",
    ".ogv", ".rm", ".rmvb", ".vob", ".webm", ".wmv", ".y4m",
}  # fmt: skip
AUDIO = {
    ".aac", ".ac3", ".aif", ".aifc", ".aiff", ".alac", ".amr", ".ape", ".dts", ".eac3", ".flac",
    ".m4a", ".m4b", ".mka", ".mp2", ".mp3", ".oga", ".ogg", ".opus", ".ra", ".wav", ".weba",
    ".wma", ".wv",
}  # fmt: skip
SUBTITLE = {
    ".ass", ".dfxp", ".idx", ".lrc", ".sami", ".sbv", ".smi", ".srt", ".ssa", ".sub", ".sup",
    ".ttml", ".vtt",
}  # fmt: skip
# .ts/.mts are TypeScript here; MPEG transport streams with those names are caught by the
# NUL-byte check followed by the magic-byte check.
TEXT = {
    ".cfg", ".cjs", ".css", ".csv", ".cts", ".html", ".ini", ".js", ".json", ".jsx", ".lock",
    ".md", ".mjs", ".mts", ".py", ".pyi", ".rst", ".scss", ".sh", ".svg", ".toml", ".ts", ".tsx",
    ".tsv", ".txt", ".xml", ".yaml", ".yml",
}  # fmt: skip
RASTER = {
    ".avif", ".bmp", ".gif", ".heic", ".heif", ".ico", ".j2k", ".jp2", ".jpeg", ".jpg", ".jxl",
    ".png", ".psd", ".tif", ".tiff", ".webp",
}  # fmt: skip
SUBTITLE_DIRS = ("tests/fixtures/", "docs/examples/")
# Brand assets, the synthetic e2e mock posters, the README screenshots, docs examples, the
# frontend's static icons and the website's images (brand files, app screenshots, and the credited
# film frames in FRAMES_DIR). Playwright baselines live in "<spec>-snapshots/" directories of e2e/.
RASTER_DIRS = (
    "assets/brand/",
    "e2e/mocks/fixtures/",
    "docs/screenshots/",
    "docs/examples/",
    "frontend/public/",
    "website/img/",
    "website/favicon.ico",
)
FRAMES_DIR = "website/img/frames/"
RIGHTS = FRAMES_DIR + "CREDITS.md"
RIGHTS_FIELDS = (
    "Files", "Title", "Author", "Year", "Licence", "Source page", "File URL", "Segment", "Changes",
)  # fmt: skip
SNAPSHOT_DIR_SUFFIX = "-snapshots"
RASTER_WHERE = f"{', '.join(RASTER_DIRS)} and e2e/**/*{SNAPSHOT_DIR_SUFFIX}/"
HEAD = 4096
# ISO base media "ftyp" major brands of HEIF/HEIC stills and sequences (ISO/IEC 23008-12).
HEIF_BRANDS = (
    b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1",
)  # fmt: skip


def media_magic(head: bytes) -> str | None:
    """Name of the audio/video container ``head`` starts with, if any."""
    riff_kind = head[8:12]
    checks = (
        (head.startswith(b"\x1a\x45\xdf\xa3"), "Matroska/WebM"),
        (head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide"), "MP4/QuickTime"),
        (head.startswith(b"RIFF") and riff_kind in (b"AVI ", b"WAVE"), "AVI/WAV"),
        (head.startswith(b"FORM") and riff_kind in (b"AIFF", b"AIFC"), "AIFF"),
        (head.startswith((b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3")), "MPEG program stream"),
        (len(head) > 376 and head[0] == head[188] == head[376] == 0x47, "MPEG transport stream"),
        (head.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"), "ASF/WMV/WMA"),
        (head.startswith(b"FLV\x01"), "FLV"),
        (head.startswith(b"OggS"), "Ogg"),
        (head.startswith(b"fLaC"), "FLAC"),
        (head.startswith(b"ID3"), "MP3"),
        # frame sync; FF FE and FF FF are left out because FF FE is the UTF-16 byte order mark
        (len(head) > 1 and head[0] == 0xFF and 0xE0 <= head[1] < 0xFE, "MPEG audio/ADTS"),
        (head.startswith(b"\x0b\x77"), "AC-3"),
        (head.startswith(b"\x7f\xfe\x80\x01"), "DTS"),
        (head.startswith(b"#!AMR"), "AMR"),
        (head.startswith(b"MAC "), "Monkey's Audio"),
        (head.startswith(b".RMF"), "RealMedia"),
        (head.startswith(b"wvpk"), "WavPack"),
    )
    return next((name for matched, name in checks if matched), None)


def image_magic(head: bytes) -> str | None:
    """Name of the raster image format ``head`` starts with, if any."""
    checks = (
        (head.startswith(b"\x89PNG\r\n\x1a\n"), "PNG"),
        (head.startswith(b"\xff\xd8\xff"), "JPEG"),
        (head.startswith((b"GIF87a", b"GIF89a")), "GIF"),
        (head.startswith(b"RIFF") and head[8:12] == b"WEBP", "WebP"),
        # "BM" alone is too common; the four reserved header bytes of a BMP are always zero
        (head.startswith(b"BM") and head[6:10] == b"\x00" * 4, "BMP"),
        (head.startswith((b"II*\x00", b"MM\x00*")), "TIFF"),
        (head.startswith(b"\x00\x00\x01\x00"), "ICO"),
        (head[4:8] == b"ftyp" and head[8:12] in (b"avif", b"avis"), "AVIF"),
        (head[4:8] == b"ftyp" and head[8:12] in HEIF_BRANDS, "HEIF"),
        (head.startswith((b"\xff\x0a", b"\x00\x00\x00\x0cJXL \r\n\x87\n")), "JPEG XL"),
        (head.startswith((b"\x00\x00\x00\x0cjP  \r\n\x87\n", b"\xff\x4f\xff\x51")), "JPEG 2000"),
        (head.startswith(b"8BPS"), "Photoshop"),
    )
    return next((name for matched, name in checks if matched), None)


def raster_allowed(rel: str) -> bool:
    """Whether a raster image may live at ``rel`` (a POSIX path relative to the repository root)."""
    folders = rel.split("/")[:-1]
    snapshot = rel.startswith("e2e/") and any(f.endswith(SNAPSHOT_DIR_SUFFIX) for f in folders)
    return snapshot or rel.startswith(RASTER_DIRS)


def violation(root: Path, rel: str) -> str | None:
    """Why ``rel`` (a POSIX path relative to ``root``) may not be committed, or ``None``."""
    suffix = Path(rel).suffix.lower()
    if suffix in VIDEO or suffix in AUDIO:
        return f"{'video' if suffix in VIDEO else 'audio'} file ({suffix})"
    if suffix in SUBTITLE and not rel.startswith(SUBTITLE_DIRS):
        return f"subtitle file ({suffix}) outside {' and '.join(SUBTITLE_DIRS)}"
    if suffix in RASTER and not raster_allowed(rel):
        return f"raster image ({suffix}) outside {RASTER_WHERE}"
    path = root / rel
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as f:
        head = f.read(HEAD)
    if suffix in TEXT and b"\x00" not in head:
        return None
    # Images first: AVIF and HEIF share the ISO base media "ftyp" box with MP4.
    if image := image_magic(head):
        allowed = raster_allowed(rel)
        return None if allowed else f"raster image ({image} data) outside {RASTER_WHERE}"
    kind = media_magic(head)
    return f"{kind} data" if kind else None


def rights_problems(root: Path, files: list[str]) -> list[tuple[str, str]]:
    """Brief D18 frames: every file in FRAMES_DIR needs an entry in RIGHTS, every entry needs every
    field of RIGHTS_FIELDS, and every file an entry names must be one of ``files``."""
    frames = {rel.removeprefix(FRAMES_DIR) for rel in files if rel.startswith(FRAMES_DIR)}
    frames.discard(RIGHTS.removeprefix(FRAMES_DIR))
    rights = root / RIGHTS
    text = rights.read_text(encoding="utf-8") if rights.is_file() else ""
    problems: list[tuple[str, str]] = []
    named: set[str] = set()
    for entry in re.split(r"^## ", text, flags=re.M)[1:]:
        heading = entry.splitlines()[0].strip()
        fields = dict(re.findall(r"^- ([^:\n]+): *(\S.*)$", entry, re.M))
        if missing := [name for name in RIGHTS_FIELDS if name not in fields]:
            problems.append((RIGHTS, f"entry {heading!r} has no {', '.join(missing)}"))
        files_named = re.findall(r"`([^`]+)`", fields.get("Files", ""))
        if not files_named:
            problems.append((RIGHTS, f"entry {heading!r} names no file"))
        for name in files_named:
            named.add(name)
            if name not in frames:
                problems.append((RIGHTS, f"entry {heading!r} names {name}, which does not exist"))
    problems += [(FRAMES_DIR + n, f"frame without an entry in {RIGHTS}") for n in frames - named]
    return sorted(problems)


def repo_files(root: Path) -> list[str]:
    command = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others"]
    out = subprocess.run(  # noqa: S603 - fixed git command, no shell
        [*command, "--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout
    return sorted({p for p in out.decode().split("\0") if p})


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0] if args else Path(__file__).resolve().parent.parent)
    files = repo_files(root)
    problems = [(rel, why) for rel in files if (why := violation(root, rel))]
    problems += rights_problems(root, files)
    for rel, why in problems:
        print(f"{rel}: {why}", file=sys.stderr)
    if problems:
        print(f"check_no_media: {len(problems)} problem(s), see brief D18")
        return 1
    print("check_no_media: no media, stray subtitle files or uncredited frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())

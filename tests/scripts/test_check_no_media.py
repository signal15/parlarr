import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_no_media.py"

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_no_media", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load()

# Container headers only: a few bytes of each format, no actual media content.
MAGIC = {
    "mkv": b"\x1a\x45\xdf\xa3\x01\x00\x00\x00",
    "mp4": b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00",
    "avi": b"RIFF\x24\x00\x00\x00AVI LIST",
    "wav": b"RIFF\x24\x00\x00\x00WAVEfmt ",
    "aiff": b"FORM\x00\x00\x00\x00AIFF",
    "mpeg-ps": b"\x00\x00\x01\xba\x44\x00",
    "mpeg-ts": (b"\x47" + b"\x00" * 187) * 3,
    "asf": b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9",
    "flv": b"FLV\x01\x05",
    "ogg": b"OggS\x00\x02",
    "flac": b"fLaC\x00\x00\x00\x22",
    "mp3-id3": b"ID3\x04\x00",
    "mp3-frame": b"\xff\xfb\x90\x64",
    "ac3": b"\x0b\x77\x00\x00",
    "dts": b"\x7f\xfe\x80\x01",
    "amr": b"#!AMR\n",
    "ape": b"MAC \x96\x0f",
    "rm": b".RMF\x00\x00",
    "wavpack": b"wvpk\x00\x00",
}
NOT_MEDIA = {
    "png": b"\x89PNG\r\n\x1a\n",
    "jpeg": b"\xff\xd8\xff\xe0",
    "ico": b"\x00\x00\x01\x00",
    "webp": b"RIFF\x24\x00\x00\x00WEBPVP8 ",
    "utf16": "\ufeffhello".encode("utf-16-le"),
    "text": b"plain text",
}


# Image headers only, again no actual picture content.
IMAGE = {
    "png": NOT_MEDIA["png"],
    "jpeg": NOT_MEDIA["jpeg"],
    "gif": b"GIF89a\x01\x00\x01\x00",
    "webp": NOT_MEDIA["webp"],
    "bmp": b"BM\x3a\x00\x00\x00\x00\x00\x00\x00\x36\x00",
    "tiff-le": b"II*\x00\x08\x00\x00\x00",
    "tiff-be": b"MM\x00*\x00\x00\x00\x08",
    "ico": NOT_MEDIA["ico"],
    "avif": b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00",
    "heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00",
    "heif-mif1": b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00",
    "jxl-codestream": b"\xff\x0a\xfa\x7f",
    "jxl-container": b"\x00\x00\x00\x0cJXL \r\n\x87\n",
    "jp2": b"\x00\x00\x00\x0cjP  \r\n\x87\n",
    "j2k": b"\xff\x4f\xff\x51\x00\x2f",
    "psd": b"8BPS\x00\x01\x00\x00",
}


@pytest.mark.parametrize("name", IMAGE)
def test_image_magic_is_recognised(name: str) -> None:
    assert check.image_magic(IMAGE[name]) is not None


@pytest.mark.parametrize(
    "head", [*MAGIC.values(), b"BMW owners manual", "\ufeffhello".encode("utf-16-le")]
)
def test_media_and_text_are_not_images(head: bytes) -> None:
    assert check.image_magic(head) is None


@pytest.mark.parametrize("name", IMAGE)
def test_renamed_raster_image_is_found_by_magic_bytes(tmp_path: Path, name: str) -> None:
    """A frame saved as frame.bin (or with no extension) is still a raster image."""
    for rel in ("frame.bin", "film/frame", "docs/frame.txt"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(IMAGE[name] + b"\x00" * 16)
        result = check.violation(tmp_path, rel)
        assert result is not None and result.startswith("raster image"), (name, rel)
    allowed = tmp_path / "assets" / "brand" / "mark.bin"
    allowed.parent.mkdir(parents=True)
    allowed.write_bytes(IMAGE[name] + b"\x00" * 16)
    assert check.violation(tmp_path, "assets/brand/mark.bin") is None


def test_allowlisted_avif_is_not_mistaken_for_mp4(tmp_path: Path) -> None:
    (tmp_path / "docs" / "screenshots").mkdir(parents=True)
    (tmp_path / "docs" / "screenshots" / "library.avif").write_bytes(IMAGE["avif"])
    assert check.violation(tmp_path, "docs/screenshots/library.avif") is None


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("heic", "HEIF"),
        ("heif-mif1", "HEIF"),
        ("jxl-codestream", "JPEG XL"),
        ("jxl-container", "JPEG XL"),
        ("jp2", "JPEG 2000"),
        ("j2k", "JPEG 2000"),
        ("psd", "Photoshop"),
    ],
)
def test_still_image_formats_are_named_as_images(tmp_path: Path, name: str, kind: str) -> None:
    """HEIC shares the "ftyp" box with MP4 but must be reported as an image, not as video."""
    (tmp_path / "frame.bin").write_bytes(IMAGE[name])
    expected = f"raster image ({kind} data) outside {check.RASTER_WHERE}"
    assert check.violation(tmp_path, "frame.bin") == expected


def test_video_named_as_an_image_is_refused_even_on_the_allowlist(tmp_path: Path) -> None:
    (tmp_path / "assets" / "brand").mkdir(parents=True)
    (tmp_path / "assets" / "brand" / "logo.png").write_bytes(MAGIC["mkv"])
    assert check.violation(tmp_path, "assets/brand/logo.png") == "Matroska/WebM data"


@pytest.mark.parametrize("name", MAGIC)
def test_media_magic_is_recognised(name: str) -> None:
    assert check.media_magic(MAGIC[name]) is not None


@pytest.mark.parametrize("name", NOT_MEDIA)
def test_other_files_are_not_media(name: str) -> None:
    assert check.media_magic(NOT_MEDIA[name]) is None


@pytest.mark.parametrize(
    ("rel", "content", "reason"),
    [
        ("clip.mkv", b"", "video file"),
        ("assets/Theme.MP3", b"", "audio file"),
        ("docs/notes.srt", b"", "subtitle file"),
        ("tests/fixtures/sample.ass", b"", None),
        ("docs/examples/demo.srt", b"", None),
        ("tests/data/sample.vtt", b"", "subtitle file"),
        ("assets/brand/logo.png", NOT_MEDIA["png"], None),
        ("assets/brand/png/mark.png", NOT_MEDIA["png"], None),
        ("e2e/mocks/fixtures/style-preview/column.png", NOT_MEDIA["png"], None),
        ("docs/screenshots/library.png", NOT_MEDIA["png"], None),
        ("docs/examples/frame.jpg", NOT_MEDIA["jpeg"], None),
        ("frontend/public/icon-192.png", NOT_MEDIA["png"], None),
        ("frontend/public/favicon.ico", NOT_MEDIA["ico"], None),
        ("website/img/review-720.png", NOT_MEDIA["png"], None),
        ("website/favicon.ico", NOT_MEDIA["ico"], None),
        ("website/og/frame.png", NOT_MEDIA["png"], "raster image"),
        ("e2e/screens/library.spec.ts-snapshots/library-dark.png", NOT_MEDIA["png"], None),
        ("frontend/src/app.ts", b"export const x = 1;\n", None),
        ("recording.ts", MAGIC["mpeg-ts"], "MPEG transport stream data"),
        ("renamed.bin", MAGIC["mkv"], "Matroska/WebM data"),
        ("Makefile", b"check:\n\ttrue\n", None),
        ("README.md", b"ID3 tags are text here", None),
    ],
)
def test_violation(tmp_path: Path, rel: str, content: bytes, reason: str | None) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    result = check.violation(tmp_path, rel)
    if reason is None:
        assert result is None
    else:
        assert result is not None and result.startswith(reason)


@pytest.mark.parametrize("suffix", sorted(check.RASTER))
def test_raster_images_fail_outside_the_allowlist(tmp_path: Path, suffix: str) -> None:
    """A film frame or poster is a raster image: every raster type is refused off the allowlist."""
    for rel in (f"frame{suffix}", f"film/frame{suffix}", f"tests/fixtures/frame{suffix}"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(NOT_MEDIA["png"])
        result = check.violation(tmp_path, rel)
        assert result is not None and result.startswith("raster image"), rel
    allowed = tmp_path / "assets" / "brand" / f"mark{suffix.upper()}"
    allowed.parent.mkdir(parents=True)
    allowed.write_bytes(NOT_MEDIA["png"])
    assert check.violation(tmp_path, f"assets/brand/mark{suffix.upper()}") is None


@pytest.mark.parametrize(
    "rel",
    [
        "mockup.png",
        "docs/design/frame.png",
        "assets/frame.png",  # assets/ itself is not allowlisted, only assets/brand/
        "assets/brandish/frame.png",  # the prefix match needs the trailing slash
        "e2e/output/frame.png",
        "e2e/mocks/frame.png",  # only e2e/mocks/fixtures/
        "frontend/src/frame.webp",
        "tests/e2e-snapshots/frame.png",  # snapshot directories count only under e2e/
        "snapshots/frame.png",
        "e2e/screens/library.spec.ts-snapshots.png",  # a file, not a directory
    ],
)
def test_raster_image_outside_the_allowlist_is_refused(tmp_path: Path, rel: str) -> None:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(NOT_MEDIA["png"])
    result = check.violation(tmp_path, rel)
    assert result is not None and result.startswith("raster image")


@needs_git
def test_main_reports_a_stray_raster_image(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "poster.png").write_bytes(NOT_MEDIA["png"])
    (tmp_path / "docs" / "screenshots").mkdir(parents=True)
    (tmp_path / "docs" / "screenshots" / "ok.png").write_bytes(NOT_MEDIA["png"])
    git(tmp_path, "init", "-q")
    assert check.main([str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "poster.png: raster image" in err
    assert "ok.png" not in err


def test_missing_and_symlinked_files_are_skipped(tmp_path: Path) -> None:
    (tmp_path / "real.bin").write_bytes(MAGIC["mkv"])
    (tmp_path / "link.bin").symlink_to(tmp_path / "real.bin")
    assert check.violation(tmp_path, "link.bin") is None
    assert check.violation(tmp_path, "deleted.bin") is None


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@needs_git
def test_main_scans_tracked_and_untracked_but_not_ignored_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("local/\n")
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "film.mkv").write_bytes(MAGIC["mkv"])  # ignored: never committed
    (tmp_path / "ok.py").write_text("print('hi')\n")
    git(tmp_path, "add", ".")
    assert check.main([str(tmp_path)]) == 0
    (tmp_path / "song.flac").write_bytes(MAGIC["flac"])  # untracked but not ignored
    (tmp_path / "cue.txt.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nInvented\n")
    assert check.main([str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "song.flac: audio file" in err
    assert "cue.txt.srt: subtitle file" in err
    assert "film.mkv" not in err


# --- website frames and their rights file (brief D18, issue #115) -------------------------------

ENTRY = """## Invented frame

- Files: `xx-720.webp`, `xx-1280.jpg`
- Title: An Invented Short
- Author: Nobody in Particular
- Year: 2020
- Licence: CC BY 4.0, https://creativecommons.org/licenses/by/4.0/
- Source page: https://example.org/invented
- File URL: https://example.org/invented.webm
- Segment: 1.5 to 9.25
- Changes: frame grab, scaled; subtitles added by Parlarr
"""


def frames_repo(root: Path, names: tuple[str, ...], rights: str | None) -> list[str]:
    """Image headers named ``names`` in website/img/frames/, and the rights file if given."""
    folder = root / check.FRAMES_DIR
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(IMAGE["webp" if name.endswith(".webp") else "jpeg"])
    if rights is not None:
        (root / check.RIGHTS).write_text("# Rights\n\n" + rights, encoding="utf-8")
    files = [check.FRAMES_DIR + name for name in names]
    return files + ([check.RIGHTS] if rights is not None else [])


def test_frames_with_a_complete_rights_entry_pass(tmp_path: Path) -> None:
    files = frames_repo(tmp_path, ("xx-720.webp", "xx-1280.jpg"), ENTRY)
    assert check.rights_problems(tmp_path, files) == []
    assert all(check.violation(tmp_path, rel) is None for rel in files)


def test_a_frame_without_a_rights_entry_is_refused(tmp_path: Path) -> None:
    files = frames_repo(tmp_path, ("xx-720.webp", "xx-1280.jpg", "yy-720.webp"), ENTRY)
    assert check.rights_problems(tmp_path, files) == [
        (f"{check.FRAMES_DIR}yy-720.webp", f"frame without an entry in {check.RIGHTS}")
    ]


def test_frames_without_any_rights_file_are_refused(tmp_path: Path) -> None:
    files = frames_repo(tmp_path, ("xx-720.webp",), None)
    assert [rel for rel, _ in check.rights_problems(tmp_path, files)] == [
        f"{check.FRAMES_DIR}xx-720.webp"
    ]


def test_a_rights_entry_that_names_a_missing_file_is_refused(tmp_path: Path) -> None:
    files = frames_repo(tmp_path, ("xx-720.webp",), ENTRY)
    assert check.rights_problems(tmp_path, files) == [
        (check.RIGHTS, "entry 'Invented frame' names xx-1280.jpg, which does not exist")
    ]


@pytest.mark.parametrize("field", check.RIGHTS_FIELDS)
def test_a_rights_entry_without_a_field_is_refused(tmp_path: Path, field: str) -> None:
    entry = "".join(line for line in ENTRY.splitlines(True) if not line.startswith(f"- {field}:"))
    files = frames_repo(tmp_path, ("xx-720.webp", "xx-1280.jpg"), entry)
    problems = check.rights_problems(tmp_path, files)
    assert (check.RIGHTS, f"entry 'Invented frame' has no {field}") in problems
    if field == "Files":  # then the entry names no file and both images lack an entry
        assert (check.RIGHTS, "entry 'Invented frame' names no file") in problems
        assert len(problems) == 4


@needs_git
def test_main_reports_frames_and_rights_entries_that_do_not_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(tmp_path, "init", "-q")
    frames_repo(tmp_path, ("xx-720.webp", "xx-1280.jpg"), ENTRY)
    assert check.main([str(tmp_path)]) == 0
    (tmp_path / check.FRAMES_DIR / "xx-1280.jpg").unlink()
    (tmp_path / check.FRAMES_DIR / "zz-720.webp").write_bytes(IMAGE["webp"])
    assert check.main([str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert f"{check.FRAMES_DIR}zz-720.webp: frame without an entry" in err
    assert "names xx-1280.jpg, which does not exist" in err
    assert "xx-720.webp:" not in err


@needs_git
def test_this_repository_is_clean() -> None:
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

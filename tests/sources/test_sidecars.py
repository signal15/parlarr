from pathlib import Path

import pytest

from parlarr.sources.models import SidecarFormat
from parlarr.sources.sidecars import discover_sidecars, name_tags

BASE = "Invented Film (2031)"


@pytest.mark.parametrize(
    ("name", "fmt", "language", "forced", "hearing_impaired", "is_text", "is_image"),
    [
        pytest.param(f"{BASE}.srt", "srt", None, False, False, True, False, id="no-language"),
        pytest.param(f"{BASE}.fr.srt", "srt", "fr", False, False, True, False, id="srt"),
        pytest.param(f"{BASE}.fre.ass", "ass", "fr", False, False, True, False, id="ass-639-2"),
        pytest.param(f"{BASE}.French.ssa", "ssa", "fr", False, False, True, False, id="ssa-name"),
        pytest.param(f"{BASE}.de.vtt", "vtt", "de", False, False, True, False, id="vtt"),
        pytest.param(f"{BASE}.fr.forced.srt", "srt", "fr", True, False, True, False, id="forced"),
        pytest.param(f"{BASE}.en.sdh.srt", "srt", "en", False, True, True, False, id="sdh"),
        pytest.param(f"{BASE}.en.cc.srt", "srt", "en", False, True, True, False, id="cc"),
        pytest.param(f"{BASE}.en.hi.srt", "srt", "en", False, True, True, False, id="en-hi"),
        pytest.param(f"{BASE}.hi.srt", "srt", "hi", False, False, True, False, id="hindi"),
        pytest.param(f"{BASE}.pt-BR.SRT", "srt", "pt", False, False, True, False, id="bcp47-upper"),
        pytest.param(f"{BASE}.fr.sup", "sup", "fr", False, False, False, True, id="pgs"),
        pytest.param(f"{BASE}.it.sub", "sub", "it", False, False, True, False, id="microdvd"),
    ],
)
def test_discover_sidecars_parses_name(
    tmp_path: Path,
    name: str,
    fmt: str,
    language: str | None,
    forced: bool,
    hearing_impaired: bool,
    is_text: bool,
    is_image: bool,
) -> None:
    video = tmp_path / f"{BASE}.mkv"
    video.touch()
    (tmp_path / name).write_text("x")
    [found] = discover_sidecars(video)
    assert found.path == str((tmp_path / name).resolve())
    assert (found.format, found.language, found.forced, found.hearing_impaired) == (
        SidecarFormat(fmt),
        language,
        forced,
        hearing_impaired,
    )
    assert (found.is_text, found.is_image) == (is_text, is_image)


def test_discover_sidecars_vobsub_pair_is_image(tmp_path: Path) -> None:
    video = tmp_path / f"{BASE}.mkv"
    video.touch()
    for ext in ("idx", "sub"):
        (tmp_path / f"{BASE}.fr.{ext}").write_text("x")
    found = discover_sidecars(video)
    assert [(s.format, s.is_image, s.is_text) for s in found] == [
        (SidecarFormat.IDX, True, False),
        (SidecarFormat.SUB, True, False),
    ]


def test_discover_sidecars_skips_other_files_and_excluded(tmp_path: Path) -> None:
    video = tmp_path / f"{BASE}.mkv"
    video.touch()
    generated = tmp_path / f"{BASE}.fr.learn.ass"
    for name in (
        f"{BASE}.nfo",
        "Other Film.fr.srt",
        f"{BASE}-sample.fr.srt",
        generated.name,
        f"{BASE}.es.srt",
    ):
        (tmp_path / name).write_text("x")
    (tmp_path / f"{BASE}.dir.srt").mkdir()
    found = discover_sidecars(video, exclude=[str(generated)])
    assert [Path(s.path).name for s in found] == [f"{BASE}.es.srt"]


def test_name_tags_returns_parts_between_base_and_extension() -> None:
    video = Path(f"/media/{BASE}.mkv")
    assert name_tags(video, Path(f"/media/{BASE}.FR.Forced.srt")) == ["fr", "forced"]
    assert name_tags(video, Path(f"/media/{BASE}.srt")) == []


def test_discover_sidecars_skips_symlinks_to_other_folders(tmp_path: Path) -> None:
    media, elsewhere = tmp_path / "media", tmp_path / "elsewhere"
    media.mkdir()
    elsewhere.mkdir()
    video = media / f"{BASE}.mkv"
    video.touch()
    (elsewhere / "secret.srt").write_text("x")
    (media / f"{BASE}.fr.srt").symlink_to(elsewhere / "secret.srt")
    (media / "real.en.srt").write_text("x")
    (media / f"{BASE}.en.srt").symlink_to(media / "real.en.srt")
    assert [Path(s.path).name for s in discover_sidecars(video)] == ["real.en.srt"]

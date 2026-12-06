import os
from pathlib import Path

import pytest

from parlarr.core.paths import (
    PathMapping,
    PathNotAllowedError,
    map_to_local,
    map_to_remote,
    resolve_within,
)

MAPPINGS = [
    PathMapping(remote="/data", local="/mnt/data"),
    PathMapping(remote="/data/tv", local="/media/tv"),
    PathMapping(remote="D:\\Movies\\", local="/media/movies/"),
]


@pytest.mark.parametrize(
    ("remote", "local"),
    [
        ("/data/tv/Show/S01E01.mkv", "/media/tv/Show/S01E01.mkv"),  # longest prefix wins
        ("/data/films/a.mkv", "/mnt/data/films/a.mkv"),
        ("/data/tvshows/a.mkv", "/mnt/data/tvshows/a.mkv"),  # component boundary, not a prefix
        ("/data/tv", "/media/tv"),
        ("D:\\Movies\\Film (2001)\\film.mkv", "/media/movies/Film (2001)/film.mkv"),
        ("/elsewhere/a.mkv", "/elsewhere/a.mkv"),  # unmapped paths pass through
    ],
)
def test_map_to_local(remote: str, local: str) -> None:
    assert map_to_local(remote, MAPPINGS) == local


def test_map_to_remote() -> None:
    assert map_to_remote("/media/tv/Show/x.mkv", MAPPINGS) == "/data/tv/Show/x.mkv"
    assert map_to_remote("/media/movies/Film/film.mkv", MAPPINGS) == "D:\\Movies\\Film\\film.mkv"
    assert map_to_remote("/media/other", MAPPINGS) == "/media/other"
    assert map_to_local("/x", []) == "/x"


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    (root / "Show").mkdir(parents=True)
    (root / "Show" / "ep.mkv").write_text("not media")
    (tmp_path / "secret.txt").write_text("outside")
    return root


def test_resolve_within_accepts_paths_inside_a_root(library: Path) -> None:
    real = resolve_within(library / "Show" / "ep.mkv", [library])
    assert real == (library / "Show" / "ep.mkv").resolve()
    assert resolve_within(str(library / "Show" / ".." / "Show"), [library]) == real.parent
    assert resolve_within(library / "Show" / "new.ass", [library]).name == "new.ass"  # missing ok
    assert resolve_within(library, [library]) == library.resolve()


@pytest.mark.parametrize(
    "candidate",
    ["{root}/../secret.txt", "{root}/Show/../../secret.txt", "{root}x/Show", "/etc/passwd"],
)
def test_resolve_within_rejects_traversal(library: Path, candidate: str) -> None:
    with pytest.raises(PathNotAllowedError, match="outside"):
        resolve_within(candidate.format(root=library), [library])


@pytest.mark.parametrize("roots", ["/media", b"/media", Path("/media")])
def test_resolve_within_rejects_a_single_root_path(roots: object) -> None:
    """A bare string would be iterated per character, and "/" would allow every path."""
    with pytest.raises(TypeError):
        resolve_within("/etc/passwd", roots)  # type: ignore[arg-type]


def test_resolve_within_rejects_symlink_escape(library: Path, tmp_path: Path) -> None:
    os.symlink(tmp_path / "secret.txt", library / "Show" / "link.txt")
    os.symlink(tmp_path, library / "escape")
    with pytest.raises(PathNotAllowedError):
        resolve_within(library / "Show" / "link.txt", [library])
    with pytest.raises(PathNotAllowedError):
        resolve_within(library / "escape" / "secret.txt", [library])


def test_resolve_within_follows_symlinks_that_stay_inside(library: Path) -> None:
    os.symlink(library / "Show", library / "alias")
    assert resolve_within(library / "alias" / "ep.mkv", [library]).parent.name == "Show"


def test_resolve_within_rejects_nul_relative_and_no_roots(library: Path) -> None:
    with pytest.raises(PathNotAllowedError, match="NUL"):
        resolve_within(f"{library}/Show/ep.mkv\x00.txt", [library])
    with pytest.raises(PathNotAllowedError, match="absolute"):
        resolve_within("Show/ep.mkv", [library])
    with pytest.raises(PathNotAllowedError):
        resolve_within(library / "Show", [])


def test_resolve_within_checks_every_root(library: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    assert resolve_within(other, [library, other]) == other.resolve()

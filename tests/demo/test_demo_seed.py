"""The demo seed, its artwork and the launcher, in process (docs/design/04-testing.md section 12.1;
``tests/e2e/test_demo.py`` starts the real thing)."""

from __future__ import annotations

import json
import sqlite3
import struct
import subprocess
import sys
import zlib
from contextlib import closing
from pathlib import Path

import httpx2
import pytest

import parlarr.demo
from parlarr import cli
from parlarr.settings import service as settings_service
from tests.demo import seed
from tests.helpers import TESTS_DIR, has_ffmpeg, require, wait_for
from tests.mocks.arr_library import MOVIES, SERIES
from tests.synth import png

REPO_ROOT = TESTS_DIR.parent


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_artwork_is_a_deterministic_png_of_the_documented_size() -> None:
    poster = png.poster("Le Dernier Croissant")
    assert png_size(poster) == png.POSTER == (500, 750)
    assert png_size(png.fanart("Le Dernier Croissant")) == png.FANART == (1280, 720)
    assert poster == png.poster("Le Dernier Croissant")
    assert poster != png.poster("El Faro de Papel")
    # The IDAT chunk holds one filter byte plus three bytes per pixel for every row.
    length = struct.unpack(">I", poster[33:37])[0]
    assert len(zlib.decompress(poster[41 : 41 + length])) == (1 + 3 * 500) * 750


def test_fanart_keeps_the_area_behind_the_title_hero_plain() -> None:
    """Above the title text the fanart has only its gradient and the muted fish (no dark eye),
    and nothing at all on the left 60 %, where the title page's metadata column sits."""
    data = png.fanart("Les Escargots de Minuit")
    width, height = png.FANART
    length = struct.unpack(">I", data[33:37])[0]
    raw = zlib.decompress(data[41 : 41 + length])
    stride = 1 + 3 * width
    for y in range(round(height * 0.7)):
        row = raw[y * stride + 1 : (y + 1) * stride]
        pixels = {row[x : x + 3] for x in range(0, len(row), 3)}
        assert len(pixels) <= 2, f"row {y}: {len(pixels)} colours"
        left = round(width * 0.6)
        assert row[: 3 * left] == row[:3] * left, f"row {y}: drawing behind the metadata"


def test_artwork_colours_come_from_the_title() -> None:
    assert png.colours("Tokyo Bento Club") == png.colours("Tokyo Bento Club")
    assert png.colours("Tokyo Bento Club") != png.colours("Belaya Lodka")


def library_roots(config: Path) -> list[str]:
    with closing(sqlite3.connect(config / "parlarr.db")) as db:
        row = db.execute("select data from settings where section = 'media_management'").fetchone()
    data = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    roots: list[str] = data.get("library_roots", data.get("libraryRoots"))
    return roots


@pytest.mark.integration
def test_seed_only_on_a_fresh_config_dir(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Acceptance 4: ``parlarr demo --seed-only`` works on a fresh temp config dir."""
    require("ffmpeg", has_ffmpeg(), "ffmpeg/ffprobe not installed")
    monkeypatch.setattr(settings_service, "_service", settings_service._service)  # restored after
    # Without the repository on sys.path the launcher adds it.
    monkeypatch.setattr(sys, "path", [p for p in sys.path if Path(p or ".").resolve() != REPO_ROOT])
    assert cli.main(["demo", "--seed-only"]) == 0
    out = capsys.readouterr().out
    config = config_dir.resolve()
    assert f"config dir: {config}" in out
    assert "PARLARR_DEMO_URL" not in out  # the app did not start

    state = json.loads((config / "demo" / "demo.json").read_text())
    assert state["seedVersion"] == seed.SEED_VERSION and state["pid"] is None
    assert set(state["mocks"]) == set(seed.MOCKS)
    ports = [state["port"]] + [int(m["url"].rsplit(":", 1)[1]) for m in state["mocks"].values()]
    assert len(set(ports)) == len(ports)
    assert state["appUrl"] == f"http://127.0.0.1:{state['port']}"
    assert state["mocks"]["sonarr"]["apiKey"] == seed.API_KEYS["sonarr"]
    assert "apiKey" not in state["mocks"]["whisper"]

    media = Path(state["mediaRoot"])
    assert media == config / "demo" / "media"
    for title, year, *_ in MOVIES:
        video = media / "movies" / f"{title} ({year})" / f"{title} ({year}).mkv"
        assert video.stat().st_size > 10_000, video  # a synthetic file, not a placeholder
    for title, year, _, _, episodes in SERIES:
        assert len(list((media / "tv" / f"{title} ({year})" / "Season 01").glob("*.mkv"))) == len(
            episodes
        )
    artwork = sorted(p.name for p in (config / "demo" / "artwork").iterdir())
    assert len(artwork) == 2 * (len(MOVIES) + len(SERIES))
    assert png_size((config / "demo" / "artwork" / "movie-1-poster.png").read_bytes()) == (500, 750)
    # Only what a Docker deployment gets from its environment: the media root as a library root.
    assert library_roots(config) == [str(media)]

    # A second run reuses the seed and its ports; --port replaces only the app port.
    video = media / "movies" / "Le Dernier Croissant (2022)" / "Le Dernier Croissant (2022).mkv"
    inode = video.stat().st_ino
    assert cli.main(["demo", "--seed-only", "--port", "5555"]) == 0
    again = json.loads((config / "demo" / "demo.json").read_text())
    assert again["mocks"] == state["mocks"] and again["port"] == 5555
    assert video.stat().st_ino == inode


def test_demo_needs_a_source_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(parlarr.demo, "REPO_ROOT", tmp_path)  # like site-packages: no tests/demo
    assert cli.main(["demo"]) == 2
    assert "parlarr demo needs a source checkout" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["70000", "-1", "x"])
def test_demo_port_must_be_between_0_and_65535(port: str) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["demo", "--port", port])
    assert exit_info.value.code == 2


@pytest.mark.integration
def test_mocks_main_serves_the_named_mocks(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "mocks.json"
    process = subprocess.Popen(
        [sys.executable, "-m", "tests.mocks", "sonarr", "whisper", "--state-file", str(state_file)],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
    )
    try:
        wait_for(state_file.exists, timeout=30)
        state = json.loads(state_file.read_text())
        assert set(state) == {"sonarr", "whisper"}
        sonarr = state["sonarr"]
        status = httpx2.get(
            sonarr["url"] + "/api/v3/system/status", headers={"X-Api-Key": sonarr["apiKey"]}
        )
        assert status.json()["appName"] == "Sonarr"
        assert httpx2.get(state["whisper"]["url"] + "/health").json() == {"status": "ok"}
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_mocks_main_needs_a_name() -> None:
    from tests.mocks.__main__ import main

    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2

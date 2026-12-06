"""The demo seed (docs/design/04-testing.md section 12.1).

``seed(config_dir)`` lays out the invented library of section 8.6 under ``<config>/demo/media``
(synthetic test patterns from ``tests/synth``), writes generated artwork (``tests/synth/png.py``),
reserves a port for the app and every mock and stores them in ``<config>/demo/demo.json``. A
second run with the same ``seedVersion`` reuses media, artwork and ports (D-T16), so a killed or
restarted demo keeps the connections saved in its database working.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from tests.corpus import LANGUAGES
from tests.mocks import arr, bazarr, mediaservers
from tests.mocks.arr_library import ArrLibrary, MediaSource
from tests.synth import png
from tests.synth.media import build_media

SEED_VERSION = 1
MOCKS = ("sonarr", "radarr", "bazarr", "whisper", "anthropic", "openai", "jellyfin", "notify")
API_KEYS: dict[str, str | None] = {
    "sonarr": arr.DEFAULT_KEY,
    "radarr": "fedcba9876543210fedcba9876543210",
    "bazarr": bazarr.DEFAULT_KEY,
    "whisper": None,
    "anthropic": "sk-ant-test",
    "openai": "sk-test-openai",
    "jellyfin": mediaservers.DEFAULT_TOKEN,
    "notify": None,
}
# Bazarr finds a French subtitle for Les Escargots de Minuit S01E02 (episode id 112, the
# audio-only episode) when asked: the Hybrid-with-Bazarr flow.
BAZARR_SEARCH_RESULTS = {("episode", 112, "fr")}


def demo_dir(config_dir: Path) -> Path:
    return config_dir / "demo"


def load_state(config_dir: Path) -> dict[str, Any] | None:
    """``demo.json`` when it exists and belongs to this seed version."""
    try:
        state: dict[str, Any] = json.loads((demo_dir(config_dir) / "demo.json").read_text())
    except OSError, ValueError:
        return None
    return state if state.get("seedVersion") == SEED_VERSION else None


def write_state(config_dir: Path, state: dict[str, Any]) -> None:
    path = demo_dir(config_dir) / "demo.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def mock_entry(name: str, url: str) -> dict[str, str]:
    """A mock's ``demo.json`` entry: its URL and, when it checks one, its key."""
    key = API_KEYS[name]
    return {"url": url} if key is None else {"url": url, "apiKey": key}


def free_ports(count: int) -> list[int]:
    """Ports the OS hands out for port 0, all held at once so they differ."""
    # ponytail: a port could be taken between this close and the later bind; fine for a demo.
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]


def media_source(cache: Path) -> MediaSource:
    """Synthetic video per (variant, language), built once into ``cache``. There is no English
    corpus, so the English title gets the French file with its audio track tagged ``eng``."""

    def media(variant: str, language: str) -> Path:
        out = cache / f"{variant}-{language}"
        if language not in LANGUAGES:  # English (the native title)
            source = media(variant, "fr")
            target = out / source.name
            if not target.exists():
                out.mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0", "-c", "copy"]
                    + ["-metadata:s:a:0", f"language={language}", str(target)],
                    check=True,
                    timeout=60,
                )
            return target
        found = sorted(out.glob("*.mkv"))
        return found[0] if found else build_media(out, variant=variant, language=language).video

    return media


def library(config_dir: Path) -> ArrLibrary:
    """The invented library on disk (files are hard links into the synthetic cache)."""
    root = demo_dir(config_dir)
    lib = ArrLibrary.build(root / "media", media=media_source(root / "synth"))
    # The primary e2e title is the top recommendation: a well-rated film with many votes.
    croissant = next(m for m in lib.movies if m.title == "Le Dernier Croissant")
    croissant.rating, croissant.votes = 8.4, 12_000
    return lib


def write_artwork(config_dir: Path, lib: ArrLibrary) -> None:
    folder = demo_dir(config_dir) / "artwork"
    folder.mkdir(parents=True, exist_ok=True)
    titles = [("series", s.id, s.title) for s in lib.series]
    titles += [("movie", m.id, m.title) for m in lib.movies]
    for kind, item_id, title in titles:
        for name, draw in (("poster", png.poster), ("fanart", png.fanart)):
            path = folder / f"{kind}-{item_id}-{name}.png"
            if not path.exists():
                path.write_bytes(draw(title))


def seed(config_dir: Path, *, port: int = 0) -> tuple[dict[str, Any], ArrLibrary, bool]:
    """Seed (or reuse) the demo in ``config_dir``; returns the state for ``demo.json``, the
    library and whether the seed is new. ``port`` 0 keeps the saved app port (or picks one)."""
    old = load_state(config_dir)
    demo_dir(config_dir).mkdir(parents=True, exist_ok=True)
    lib = library(config_dir)
    write_artwork(config_dir, lib)
    if old is None:
        ports = dict(zip(("app", *MOCKS), free_ports(1 + len(MOCKS)), strict=True))
    else:
        ports = {"app": old["port"]}
        ports |= {name: int(old["mocks"][name]["url"].rsplit(":", 1)[1]) for name in MOCKS}
    if port:
        ports["app"] = port
    state = {
        "seedVersion": SEED_VERSION,
        "appUrl": f"http://127.0.0.1:{ports['app']}",
        "port": ports["app"],
        "pid": None,
        "mediaRoot": str(lib.media_root),
        "mocks": {name: mock_entry(name, f"http://127.0.0.1:{ports[name]}") for name in MOCKS},
    }
    write_state(config_dir, state)
    return state, lib, old is None

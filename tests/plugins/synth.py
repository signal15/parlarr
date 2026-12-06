"""Synthetic media fixtures (docs/design/04-testing.md sections 5.2 and 6.4)."""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

from tests.helpers import has_ffmpeg, require
from tests.synth.media import SynthMedia, build_media

SynthFactory = Callable[..., SynthMedia]


@cache
def tesseract_languages() -> frozenset[str]:
    """Installed tesseract traineddata names; empty when tesseract is missing."""
    if shutil.which("tesseract") is None:
        return frozenset()
    out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, check=False)
    return frozenset(line.strip() for line in (out.stdout or out.stderr).splitlines()[1:])


@pytest.fixture(scope="session")
def _synth_cache(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., SynthMedia]:
    built: dict[tuple[str, str, str], SynthMedia] = {}

    def get(variant: str = "full", language: str = "fr", audio: str = "tone") -> SynthMedia:
        require("ffmpeg", has_ffmpeg(), "ffmpeg/ffprobe not installed")
        key = (variant, language, audio)
        if key not in built:
            out = tmp_path_factory.mktemp(f"synth-{variant}-{language}-{audio}")
            built[key] = build_media(out, variant=variant, language=language, audio=audio)
        return built[key]

    return get


@pytest.fixture(scope="session")
def synth_media(_synth_cache: Callable[..., SynthMedia]) -> SynthMedia:
    """The full French synthetic file, built once per session. Never write next to it."""
    return _synth_cache()


@pytest.fixture
def synth_media_factory(_synth_cache: Callable[..., SynthMedia], tmp_path: Path) -> SynthFactory:
    """``synth_media_factory(variant="full", language="fr", audio="tone")`` copies the cached
    build into the test's own ``tmp_path``, so tests may add, rename or delete files."""
    copies = 0

    def make(variant: str = "full", language: str = "fr", audio: str = "tone") -> SynthMedia:
        nonlocal copies
        source = _synth_cache(variant, language, audio)
        copies += 1
        out = tmp_path / f"media-{copies}"
        shutil.copytree(source.video.parent, out)
        return dataclasses.replace(
            source,
            video=out / source.video.name,
            sidecars={key: out / path.name for key, path in source.sidecars.items()},
        )

    return make


@pytest.fixture
def tesseract() -> frozenset[str]:
    """Skips (or fails under PARLARR_REQUIRE) unless tesseract has eng and fra traineddata."""
    langs = tesseract_languages()
    require(
        "tesseract", {"eng", "fra"} <= langs, "tesseract with eng and fra traineddata not installed"
    )
    return langs

"""Sonarr/Radarr fixtures (docs/design/04-testing.md section 5.2, PR-12): ``arr_library`` (the
invented library on top of the synthetic media), ``sonarr_mock``, ``radarr_mock``, their served
URLs, ``webhook_payload(kind, event)`` and ``media_management(...)``."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from string import Template
from typing import Any

import pytest
from pydantic import Field

from parlarr.core.models import CamelModel
from parlarr.integrations.connections import ConnectionRow, store
from parlarr.settings import service as settings_service
from tests.helpers import TESTS_DIR
from tests.mocks import arr
from tests.mocks.arr_library import ArrLibrary, MediaSource
from tests.mocks.server import serve
from tests.synth.media import SynthMedia

WEBHOOKS = TESTS_DIR / "fixtures" / "webhooks"
SONARR_KEY = arr.DEFAULT_KEY
RADARR_KEY = "fedcba9876543210fedcba9876543210"


@pytest.fixture(scope="session")
def arr_media(
    _synth_cache: Callable[..., SynthMedia], tmp_path_factory: pytest.TempPathFactory
) -> MediaSource:
    """Synthetic video per (variant, language). The generator has no English corpus, so the
    English title gets the French audio-only file with its audio track tagged ``eng``."""
    english: dict[str, Path] = {}

    def media(variant: str, language: str) -> Path:
        if language != "en":
            return _synth_cache(variant, language).video
        if variant not in english:
            source = _synth_cache(variant, "fr").video
            target = tmp_path_factory.mktemp(f"arr-en-{variant}") / source.name
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(source),
                    "-map",
                    "0",
                    "-c",
                    "copy",
                    "-metadata:s:a:0",
                    "language=eng",
                    str(target),
                ],
                check=True,
                timeout=60,
            )
            english[variant] = target
        return english[variant]

    return media


@pytest.fixture
def arr_library(tmp_path: Path, arr_media: MediaSource) -> ArrLibrary:
    """The invented library in this test's own media root (files are hard links)."""
    return ArrLibrary.build(tmp_path / "media", media=arr_media)


@pytest.fixture
def sonarr_mock(arr_library: ArrLibrary) -> arr.ArrMock:
    return arr.create_app("sonarr", arr_library, api_key=SONARR_KEY)


@pytest.fixture
def radarr_mock(arr_library: ArrLibrary) -> arr.ArrMock:
    return arr.create_app("radarr", arr_library, api_key=RADARR_KEY)


@pytest.fixture
def sonarr_url(sonarr_mock: arr.ArrMock) -> Iterator[str]:
    with serve(sonarr_mock) as url:
        yield url


@pytest.fixture
def radarr_url(radarr_mock: arr.ArrMock) -> Iterator[str]:
    with serve(radarr_mock) as url:
        yield url


@pytest.fixture
def webhook_payload(arr_library: ArrLibrary) -> Callable[[str, str], dict[str, Any]]:
    """``webhook_payload("sonarr", "Download")``: an invented payload from
    ``tests/fixtures/webhooks``, with ``$media_root`` set to the root the apps report."""

    def load(kind: str, event: str) -> dict[str, Any]:
        text = (WEBHOOKS / kind / f"{event}.json").read_text(encoding="utf-8")
        text = Template(text).substitute(media_root=arr_library.remote_root)
        data: dict[str, Any] = json.loads(text)
        return data

    return load


class _MediaManagement(CamelModel):
    """Stand-in for PR-10's ``media_management`` section while it does not exist."""

    library_roots: list[str] = Field(default_factory=list)
    path_mappings: list[dict[str, str]] = Field(default_factory=list)


@pytest.fixture
def media_management() -> Callable[..., Awaitable[None]]:
    """``await media_management(roots=[...], mappings=[(remote, local)])`` on the running
    settings service (the real section once PR-10 has added it)."""

    async def configure(
        roots: list[str | Path], mappings: list[tuple[str, str]] | None = None
    ) -> None:
        service = settings_service.get_service()
        values = {
            "libraryRoots": [str(root) for root in roots],
            "pathMappings": [{"remote": r, "local": loc} for r, loc in mappings or []],
        }
        if "media_management" in service.sections:
            current = (await service.get_by_name("media_management")).model_dump(by_alias=True)
            await service.put("media_management", current | values)
        else:
            service._values["media_management"] = _MediaManagement.model_validate(values)

    return configure


async def add_connection(
    kind: str, url: str, *, name: str | None = None, key: str | None = None, **config: Any
) -> ConnectionRow:
    """Store a Sonarr/Radarr connection (camelCase config keys)."""
    default = SONARR_KEY if kind == "sonarr" else RADARR_KEY
    body = {"baseUrl": url, "apiKey": key or default, **config}
    return await store.create(kind, name or kind.title(), True, body)

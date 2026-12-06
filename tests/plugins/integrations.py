"""Bazarr, media-server and notification fixtures (docs/design/04-testing.md section 5.2, PR-13):
``bazarr_mock``/``bazarr_url`` (on the invented ``arr_library``), ``jellyfin_mock``,
``emby_mock``, ``plex_mock`` and their URLs, ``notify_mock``/``notify_url`` and ``smtp_sink``."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path

import pytest

from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from tests.mocks import bazarr, mediaservers, notify
from tests.mocks.arr_library import ArrLibrary
from tests.mocks.server import serve
from tests.mocks.smtp import serve_smtp

BAZARR_KEY = bazarr.DEFAULT_KEY
MEDIA_TOKEN = mediaservers.DEFAULT_TOKEN
SMTP_AUTH = ("parlarr-user", "smtp-test-password")


@pytest.fixture
def bazarr_mock(arr_library: ArrLibrary) -> bazarr.BazarrMock:
    return bazarr.create_app(library=arr_library)


@pytest.fixture
def bazarr_url(bazarr_mock: bazarr.BazarrMock) -> Iterator[str]:
    with serve(bazarr_mock) as url:
        yield url


@pytest.fixture
def jellyfin_mock() -> mediaservers.MediaServerMock:
    return mediaservers.create_app("jellyfin")


@pytest.fixture
def emby_mock() -> mediaservers.MediaServerMock:
    return mediaservers.create_app("emby")


@pytest.fixture
def plex_mock() -> mediaservers.MediaServerMock:
    return mediaservers.create_app("plex")


@pytest.fixture
def jellyfin_url(jellyfin_mock: mediaservers.MediaServerMock) -> Iterator[str]:
    with serve(jellyfin_mock) as url:
        yield url


@pytest.fixture
def emby_url(emby_mock: mediaservers.MediaServerMock) -> Iterator[str]:
    with serve(emby_mock) as url:
        yield url


@pytest.fixture
def plex_url(plex_mock: mediaservers.MediaServerMock) -> Iterator[str]:
    with serve(plex_mock) as url:
        yield url


@pytest.fixture
def notify_mock() -> notify.NotifyMock:
    return notify.create_app()


@pytest.fixture
def notify_url(notify_mock: notify.NotifyMock) -> Iterator[str]:
    with serve(notify_mock) as url:
        yield url


@pytest.fixture
def smtp_sink() -> Iterator[tuple[str, int, list[EmailMessage]]]:
    """(host, port, received messages) of an SMTP sink that wants ``SMTP_AUTH``."""
    with serve_smtp(require_auth=SMTP_AUTH) as sink:
        yield sink


async def register_output(
    video: Path, suffix: str = ".fr.learn.ass", content: bytes = b"ass", layout: str = "inline"
) -> Path:
    """Write an output next to ``video`` and register it as Parlarr's own (generated_files)."""
    path = video.with_name(video.stem + suffix)
    path.write_bytes(content)
    stat = video.stat()
    async with session_scope() as session:
        session.add(
            GeneratedFile(
                path=str(path),
                video_path=str(video),
                language="fr",
                kind="ass",
                layout=layout,
                sha256=hashlib.sha256(content).hexdigest(),
                size=len(content),
                video_size=stat.st_size,
                video_mtime_ns=stat.st_mtime_ns,
            )
        )
    return path

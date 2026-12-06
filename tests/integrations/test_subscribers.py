"""Rescan after outputs are written (02-contracts.md section 11.6)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import pytest

from parlarr.core import events
from parlarr.integrations import subscribers
from parlarr.integrations.connections import store
from parlarr.library.sync import LibrarySync
from tests.mocks import arr
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.arr import add_connection
from tests.plugins.jobs import wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
async def running(job_db: None, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.setattr(subscribers, "DEBOUNCE_S", 0.05)
    await subscribers.start()
    try:
        yield
    finally:
        await wait_until(_handlers_done)  # no handler may hold a DB connection at teardown
        await subscribers.stop()


async def _handlers_done() -> bool:
    return not events.bus._tasks


def written(path: str) -> None:
    events.bus.publish(
        events.EventType.OUTPUT_WRITTEN,
        events.OutputWritten(
            job_id=1, video_path=path, language="fr", files=[], title_kind=None, title_id=None
        ),
    )


async def synced(
    library: ArrLibrary, media_management: Callable[..., Awaitable[None]], *urls: tuple[str, str]
) -> list[int]:
    await media_management(roots=[library.media_root])
    ids = [(await add_connection(kind, url)).id for kind, url in urls]
    await LibrarySync().sync(None, full=False)
    return ids


async def test_output_written_triggers_one_rescan_per_title(
    running: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    radarr_mock: arr.ArrMock,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    await synced(arr_library, media_management, ("sonarr", sonarr_url), ("radarr", radarr_url))
    episode = arr_library.series[0].episodes[0].file
    movie = arr_library.movies[3].file
    assert episode and movie
    written(str(episode.path.resolve()))
    written(str(episode.path.resolve()))  # debounced: the same title within 30 s
    written(str(movie.path.resolve()))

    async def done() -> bool:
        return bool(sonarr_mock.commands and radarr_mock.commands)

    await wait_until(done)
    await wait_until(lambda: _idle())
    assert sonarr_mock.commands == [{"name": "RescanSeries", "seriesId": 1}]
    assert radarr_mock.commands == [{"name": "RescanMovie", "movieId": 4}]


async def _idle() -> bool:
    return not subscribers._pending


async def test_no_rescan_when_disabled_unknown_or_turned_off(
    running: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    [sonarr_id] = await synced(arr_library, media_management, ("sonarr", sonarr_url))
    episode = arr_library.series[0].episodes[0].file
    assert episode
    path = str(episode.path.resolve())
    assert await subscribers._rescan_key(path) == (sonarr_id, "sonarr", 1)
    assert await subscribers._rescan_key("/not/in/the/library.mkv") is None
    written("/not/in/the/library.mkv")
    await store.update(
        sonarr_id,
        name="Sonarr",
        enabled=True,
        config={"baseUrl": sonarr_url, "rescanAfterWrite": False},
    )
    assert await subscribers._rescan_key(path) is None
    written(path)
    await store.update(sonarr_id, name="Sonarr", enabled=False, config={"baseUrl": sonarr_url})
    assert await subscribers._rescan_key(path) is None
    written(path)
    await wait_until(_idle)
    assert sonarr_mock.commands == []
    assert subscribers._pending == {}


async def test_rescan_failure_is_logged_not_raised(
    running: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: Callable[..., Awaitable[None]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await synced(arr_library, media_management, ("sonarr", sonarr_url))
    sonarr_mock.fail("POST /api/v3/command", status=500)
    episode = arr_library.series[0].episodes[0].file
    assert episode
    written(str(episode.path.resolve()))

    async def logged() -> bool:
        return "rescan of title 1" in caplog.text

    await wait_until(logged)
    assert sonarr_mock.calls_to("POST", "/api/v3/command")


async def test_stop_cancels_pending_rescans(
    job_db: None,
    monkeypatch: pytest.MonkeyPatch,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    monkeypatch.setattr(subscribers, "DEBOUNCE_S", 30.0)
    await subscribers.start()
    await synced(arr_library, media_management, ("sonarr", sonarr_url))
    episode = arr_library.series[0].episodes[0].file
    assert episode
    written(str(episode.path.resolve()))

    async def pending() -> bool:
        return bool(subscribers._pending)

    await wait_until(pending)
    await wait_until(_handlers_done)
    await subscribers.stop()
    assert subscribers._pending == {} and sonarr_mock.commands == []

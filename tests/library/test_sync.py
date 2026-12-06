"""Library sync against real mock Sonarr/Radarr servers (02-contracts.md section 12)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.db.models.library import Episode, MediaFile, Movie, Season, Series
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.jobs import queue
from parlarr.jobs.payloads import JobType, LibrarySyncPayload, RequestedBy
from parlarr.library import jobs as library_jobs
from parlarr.library.sync import (
    FULL_SYNC_INTERVAL_S,
    NO_ROOTS,
    LibrarySync,
    library_sync,
    media_paths,
)
from tests.mocks import arr
from tests.mocks.arr_library import ArrLibrary, MediaSource
from tests.mocks.server import serve
from tests.plugins.arr import RADARR_KEY, SONARR_KEY, add_connection
from tests.plugins.jobs import EventLog, wait_status

pytestmark = pytest.mark.anyio

MediaManagement = Callable[..., Awaitable[None]]
sync = LibrarySync()


async def rows(model: Any, *where: Any) -> list[Any]:
    async with session_scope() as session:
        return list(await session.scalars(sa.select(model).where(*where).order_by(model.id)))


def episode_requests(mock: arr.ArrMock) -> list[str]:
    return [call.query["seriesId"][0] for call in mock.calls_to("GET", "/api/v3/episode")]


@pytest.fixture
def two_sonarrs(tmp_path: Path, arr_media: MediaSource) -> Iterator[tuple[str, str, ArrLibrary]]:
    """Sonarr A serves Les Escargots de Minuit, Sonarr B Tokyo Bento Club (one media root)."""
    root = tmp_path / "media"
    a = ArrLibrary.build(root, media=arr_media, only={"Les Escargots de Minuit"})
    b = ArrLibrary.build(root, media=arr_media, only={"Tokyo Bento Club"})
    with (
        serve(arr.create_app("sonarr", a, api_key=SONARR_KEY, name="A")) as url_a,
        serve(arr.create_app("sonarr", b, api_key=SONARR_KEY, name="B")) as url_b,
    ):
        yield url_a, url_b, a


async def test_two_sonarr_and_one_radarr_sync_fully(
    job_db: None,
    two_sonarrs: tuple[str, str, ArrLibrary],
    radarr_url: str,
    arr_library: ArrLibrary,
    media_management: MediaManagement,
    event_log: type[EventLog],
) -> None:
    url_a, url_b, library_a = two_sonarrs
    await media_management(roots=[library_a.media_root, arr_library.media_root])
    a = await add_connection("sonarr", url_a, name="Sonarr A")
    await add_connection("sonarr", url_b, name="Sonarr B")
    await add_connection("radarr", radarr_url)
    log = event_log(
        events.EventType.LIBRARY_ITEM_CHANGED,
        events.EventType.LIBRARY_SYNC_STARTED,
        events.EventType.LIBRARY_SYNC_FINISHED,
    )

    result = await sync.sync(None, full=True)

    assert result.errors == []
    series = await rows(Series)
    assert [s.title for s in series] == ["Les Escargots de Minuit", "Tokyo Bento Club"]
    escargots = series[0]
    assert escargots.connection_id == a.id
    assert (escargots.original_language, escargots.tags, escargots.quality_profile) == (
        "fr",
        ["learn"],
        "HD-1080p",
    )
    assert escargots.path == str(library_a.media_root / "tv" / "Les Escargots de Minuit (2023)")
    assert escargots.poster_url and escargots.poster_url.startswith("/MediaCover/1/poster.jpg")
    assert len(await rows(Movie)) == 5
    files = await rows(MediaFile)
    assert len(files) == 8  # 3 episode files + 5 movie files
    assert all(Path(f.path).is_file() and Path(f.path).is_absolute() for f in files)
    by_path = {Path(f.path).name: f for f in files}
    pilot = by_path["Les Escargots de Minuit - S01E01 - La Pluie.mkv"]
    assert pilot.audio_languages == ["fr"] and pilot.subtitle_languages == ["fr", "en"]
    assert (pilot.quality, pilot.runtime_ms, pilot.kind) == ("Bluray-1080p", 60_000, "episode")
    episodes = await rows(Episode)
    assert [(e.season_number, e.episode_number) for e in episodes] == [(1, 1), (1, 2), (1, 1)]
    assert all(e.media_file_id for e in episodes)
    assert len(await rows(Season)) == 2
    croissant = (await rows(Movie, Movie.title == "Le Dernier Croissant"))[0]
    assert (croissant.rating, croissant.votes, croissant.has_file) == (6.5, 500, True)  # TMDb
    lighthouse = (await rows(Movie, Movie.title == "The Quiet Lighthouse"))[0]
    assert lighthouse.original_language == "en"
    # Counters follow the published changes: 2 series, 5 movies, 3 episodes, 8 files.
    assert (result.added, result.updated, result.removed) == (18, 0, 0)
    assert len(log.of(events.EventType.LIBRARY_ITEM_CHANGED)) == 18
    assert log.of(events.EventType.LIBRARY_SYNC_STARTED) == [{"connectionId": None, "full": True}]
    assert log.of(events.EventType.LIBRARY_SYNC_FINISHED)[0]["added"] == 18


async def test_second_run_is_incremental(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    radarr_mock: arr.ArrMock,
    radarr_url: str,
    media_management: MediaManagement,
    event_log: type[EventLog],
) -> None:
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    await sync.sync(None, full=False)
    assert sorted(episode_requests(sonarr_mock)) == ["1", "2"]
    sonarr_mock.reset()
    log = event_log(events.EventType.LIBRARY_ITEM_CHANGED)

    unchanged = await sync.sync(None, full=False)

    assert (unchanged.added, unchanged.updated, unchanged.removed) == (0, 0, 0)
    assert episode_requests(sonarr_mock) == []  # nothing refetched
    assert log.of(events.EventType.LIBRARY_ITEM_CHANGED) == []

    arr_library.add_episode_file(1, 1, 3, title="Le Marché", variant="audio_only")
    arr_library.movies[0].rating = 9.0
    changed = await sync.sync(None, full=False)

    assert episode_requests(sonarr_mock) == ["1"]  # only the changed series
    # Added: the episode and its file. Updated: the series fingerprint and the movie rating.
    assert (changed.added, changed.updated, changed.removed) == (2, 2, 0)
    changes = log.of(events.EventType.LIBRARY_ITEM_CHANGED)
    assert sorted((c["kind"], c["change"]) for c in changes) == [
        ("episode", "added"),
        ("media_file", "added"),
        ("movie", "updated"),
        ("series", "updated"),
    ]
    new_file = next(c for c in changes if c["kind"] == "media_file")
    assert new_file["videoPath"].endswith("S01E03 - Le Marché.mkv")


async def test_full_sync_refetches_everything_but_writes_only_changes(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: MediaManagement,
    event_log: type[EventLog],
) -> None:
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await sync.sync(None, full=True)
    sonarr_mock.reset()
    log = event_log(events.EventType.LIBRARY_ITEM_CHANGED)
    renamed = arr_library.move(1102, "Les Escargots de Minuit (2023) - S01E02 - Le Phare.mkv")

    result = await sync.sync(None, full=True)

    assert sorted(episode_requests(sonarr_mock)) == ["1", "2"]
    assert (result.added, result.updated, result.removed) == (0, 1, 0)
    [change] = log.of(events.EventType.LIBRARY_ITEM_CHANGED)
    assert (change["kind"], change["change"]) == ("media_file", "renamed")
    assert change["videoPath"] == str(renamed.path)
    assert change["previousPath"].endswith("Les Escargots de Minuit - S01E02 - Le Phare.mkv")


async def test_chain_rename_within_a_title_moves_into_the_freed_path(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_url: str,
    media_management: MediaManagement,
) -> None:
    """An episode reorder: file 1101 moves away and 1102 takes 1101's old name in one sync."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await sync.sync(None, full=True)
    [first] = await rows(MediaFile, MediaFile.arr_file_id == 1101)
    moved = arr_library.move(1101, "Les Escargots de Minuit - S01E09.mkv")
    taker = arr_library.move(1102, Path(first.path).name)

    result = await sync.sync(None, full=True)

    assert result.errors == []
    stored = {
        f.arr_file_id: f.path
        for f in await rows(MediaFile, MediaFile.arr_file_id.in_([1101, 1102]))
    }
    assert stored[1101] == str(moved.path)
    assert stored[1102] == str(taker.path) == first.path


async def test_incremental_sync_sees_a_rename(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: MediaManagement,
    event_log: type[EventLog],
) -> None:
    """A rename keeps the series statistics, so the stored path that is gone from disk is what
    makes incremental sync refetch the series."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await sync.sync(None, full=False)
    sonarr_mock.reset()
    log = event_log(events.EventType.LIBRARY_ITEM_CHANGED)
    renamed = arr_library.move(1102, "Les Escargots de Minuit (2023) - S01E02 - Le Phare.mkv")

    result = await sync.sync(None, full=False)

    assert episode_requests(sonarr_mock) == ["1"]  # only the series with the missing file
    assert (result.added, result.updated, result.removed) == (0, 1, 0)
    [change] = log.of(events.EventType.LIBRARY_ITEM_CHANGED)
    assert (change["kind"], change["change"]) == ("media_file", "renamed")
    assert change["videoPath"] == str(renamed.path)
    assert change["previousPath"].endswith("Les Escargots de Minuit - S01E02 - Le Phare.mkv")
    [stored] = await rows(MediaFile, MediaFile.arr_file_id == 1102)
    assert stored.path == str(renamed.path)


async def test_scheduled_sync_turns_full_once_a_day(
    job_runner: object,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: MediaManagement,
) -> None:
    """A mediaInfo change keeps the file size and path: incremental sync cannot see it, so
    the scheduled sync (all connections, not full) runs full when the last full one is a day
    old."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    library_jobs.register()

    async def scheduled_run() -> None:
        ref = await queue.enqueue(
            JobType.LIBRARY_SYNC,
            LibrarySyncPayload(),
            title="sync",
            requested_by=RequestedBy.SCHEDULE,
        )
        job = await wait_status(ref.id, "completed", "failed", timeout=20)
        assert job.status == "completed", job.error_message

    await scheduled_run()  # no full sync since start: full
    assert library_sync.last_full_at is not None
    file = next(f for f in arr_library.files() if f.id == 1101)
    file.language = "en"  # the app re-read the audio track
    sonarr_mock.reset()

    await scheduled_run()  # a full sync ran just now: incremental
    assert episode_requests(sonarr_mock) == []
    [stored] = await rows(MediaFile, MediaFile.arr_file_id == 1101)
    assert stored.audio_languages == ["fr"]

    library_sync.last_full_at -= FULL_SYNC_INTERVAL_S
    await scheduled_run()

    assert sorted(episode_requests(sonarr_mock)) == ["1", "2"]
    [stored] = await rows(MediaFile, MediaFile.arr_file_id == 1101)
    assert stored.audio_languages == ["en"]


async def test_paths_are_mapped_and_resolved_inside_the_roots(
    job_db: None, tmp_path: Path, arr_media: MediaSource, media_management: MediaManagement
) -> None:
    """The apps report /data/...; a mapping makes the files local. Files outside the roots are
    reported, not stored (01-architecture.md section 8)."""
    library = ArrLibrary.build(tmp_path / "media", media=arr_media, remote_root="/data")
    with serve(arr.create_app("radarr", library, api_key=RADARR_KEY)) as url:
        row = await add_connection("radarr", url)
        await media_management(roots=[library.media_root / "movies"])

        unmapped = await sync.sync(row.id, full=False)
        assert len(unmapped.errors) == 5
        assert "is outside the library roots (check the path mappings)" in unmapped.errors[0]
        assert "/data" not in unmapped.errors[0]  # file name only, never the full path
        assert await rows(MediaFile) == []
        assert len(await rows(Movie)) == 5  # titles are kept, with their mapped folder

        await media_management(
            roots=[library.media_root / "movies"], mappings=[("/data", str(library.media_root))]
        )
        mapped = await sync.sync(row.id, full=False)  # a mapping change refetches the files

    assert mapped.errors == []
    files = await rows(MediaFile)
    assert len(files) == 5
    assert all(f.path.startswith(str(library.media_root.resolve() / "movies")) for f in files)
    movie = (await rows(Movie))[0]
    assert movie.path.startswith(str(library.media_root))


async def test_without_library_roots_no_file_is_stored(
    job_db: None, arr_library: ArrLibrary, radarr_url: str
) -> None:
    """Until media_management exists (PR-10) there are no roots: every file is rejected with
    one clear error per connection."""
    assert (await media_paths()).roots == []
    await add_connection("radarr", radarr_url, name="Films")
    result = await sync.sync(None, full=False)
    assert result.errors == [f"Films: {NO_ROOTS}"]
    assert await rows(MediaFile) == []
    assert len(await rows(Movie)) == 5


async def test_a_file_listed_by_two_connections_is_stored_once(
    job_db: None, arr_library: ArrLibrary, radarr_url: str, media_management: MediaManagement
) -> None:
    await media_management(roots=[arr_library.media_root])
    first = await add_connection("radarr", radarr_url, name="Radarr A")
    await add_connection("radarr", radarr_url, name="Radarr B")

    result = await sync.sync(None, full=True)

    files = await rows(MediaFile)
    assert len(files) == 5 and {f.connection_id for f in files} == {first.id}
    assert len(result.errors) == 5
    assert all("Radarr B" in e and "already in the library" in e for e in result.errors)
    assert len(await rows(Movie)) == 10  # the titles are stored for both


async def test_symlink_escaping_the_roots_is_rejected(
    job_db: None,
    tmp_path: Path,
    arr_library: ArrLibrary,
    sonarr_url: str,
    media_management: MediaManagement,
) -> None:
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"x")
    episode = arr_library.series[0].episodes[0].file
    assert episode is not None
    episode.path.unlink()
    episode.path.symlink_to(outside)
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    result = await sync.sync(None, full=False)
    assert (
        len(result.errors) == 1 and "La Pluie.mkv is outside the library roots" in result.errors[0]
    )
    assert len(await rows(MediaFile)) == 2


async def test_removed_files_and_titles_are_deleted(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_url: str,
    media_management: MediaManagement,
    event_log: type[EventLog],
) -> None:
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await sync.sync(None, full=False)
    log = event_log(events.EventType.LIBRARY_ITEM_CHANGED)
    arr_library.remove(1102)
    with arr_library.lock:
        arr_library.series.pop()  # Tokyo Bento Club

    result = await sync.sync(None, full=False)

    assert result.removed == 3  # S01E02's file, Tokyo's file and the series
    assert [s.title for s in await rows(Series)] == ["Les Escargots de Minuit"]
    assert len(await rows(MediaFile)) == 1
    episodes = await rows(Episode)
    assert [(e.episode_number, e.media_file_id is None) for e in episodes] == [
        (1, False),
        (2, True),
    ]
    deleted = {(c["kind"], c["change"]) for c in log.of(events.EventType.LIBRARY_ITEM_CHANGED)}
    assert ("series", "deleted") in deleted and ("media_file", "deleted") in deleted


async def test_upgrade_with_a_new_file_id_at_the_same_path(
    job_db: None, arr_library: ArrLibrary, sonarr_url: str, media_management: MediaManagement
) -> None:
    await media_management(roots=[arr_library.media_root])
    row = await add_connection("sonarr", sonarr_url)
    await sync.sync(None, full=False)
    before = (await rows(MediaFile, MediaFile.arr_file_id == 1101))[0]
    upgraded = arr_library.add_episode_file(1, 1, 1, variant="full")
    assert upgraded.id == 11101

    result = await sync.sync_series(row.id, 1)

    assert result.errors == []
    [after] = await rows(MediaFile, MediaFile.path == before.path)
    assert after.arr_file_id == 11101
    episode = (await rows(Episode, Episode.arr_id == 111))[0]
    assert episode.media_file_id == after.id


async def test_tags_filter_and_disabled_connections(
    job_db: None,
    arr_library: ArrLibrary,
    radarr_url: str,
    sonarr_url: str,
    media_management: MediaManagement,
) -> None:
    await media_management(roots=[arr_library.media_root])
    await add_connection("radarr", radarr_url, tagsFilter=["Kids"])
    sonarr = await add_connection("sonarr", sonarr_url, syncEnabled=False)
    await sync.sync(None, full=False)
    assert [m.title for m in await rows(Movie)] == ["Belaya Lodka"]
    assert await rows(Series) == []  # sync disabled
    await sync.sync(sonarr.id, full=False)  # an explicit request still syncs it
    assert len(await rows(Series)) == 2
    await store.update(sonarr.id, name="Sonarr", enabled=False, config={"baseUrl": sonarr_url})
    with pytest.raises(Exception, match="disabled"):
        await sync.sync(sonarr.id, full=False)


async def test_unreachable_connection_is_reported_and_others_still_sync(
    job_db: None, arr_library: ArrLibrary, radarr_url: str, media_management: MediaManagement
) -> None:
    await media_management(roots=[arr_library.media_root])
    with serve(arr.create_app("sonarr", arr_library)) as gone:
        pass  # the port is closed again
    await add_connection("sonarr", gone, name="Down")
    await add_connection("radarr", radarr_url)
    result = await sync.sync(None, full=False)
    assert len(result.errors) == 1 and result.errors[0].startswith("Down: Sonarr: cannot reach")
    assert SONARR_KEY not in result.errors[0]
    assert len(await rows(Movie)) == 5


async def test_one_failing_title_does_not_stop_the_others(
    job_db: None,
    arr_library: ArrLibrary,
    sonarr_mock: arr.ArrMock,
    sonarr_url: str,
    media_management: MediaManagement,
) -> None:
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    sonarr_mock.fail("GET /api/v3/episodefile", status=500)
    result = await sync.sync(None, full=False)
    assert len(result.errors) == 1 and "HTTP 500" in result.errors[0]
    assert len(await rows(Series)) == 1  # the failed series is retried at the next sync
    assert len(await rows(MediaFile)) == 1


async def test_single_item_sync_of_a_deleted_series_removes_it(
    job_db: None, arr_library: ArrLibrary, sonarr_url: str, media_management: MediaManagement
) -> None:
    await media_management(roots=[arr_library.media_root])
    row = await add_connection("sonarr", sonarr_url)
    await sync.sync(None, full=False)
    with arr_library.lock:
        arr_library.series.pop()
    result = await sync.sync_series(row.id, 2)
    assert result.removed == 2  # the series and its file
    assert [s.arr_id for s in await rows(Series)] == [1]


async def test_movie_list_without_movie_file_asks_for_the_movie(
    job_db: None,
    arr_library: ArrLibrary,
    radarr_mock: arr.ArrMock,
    radarr_url: str,
    media_management: MediaManagement,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await media_management(roots=[arr_library.media_root])
    await add_connection("radarr", radarr_url)
    original = arr_library.movie_resource

    def without_file(movie: Any) -> dict[str, Any]:
        resource = original(movie)
        if movie.id == 1 and "movieFile" in resource:
            del resource["movieFile"]
        return resource

    monkeypatch.setattr(arr_library, "movie_resource", without_file)
    await sync.sync(None, full=False)
    assert [c.path for c in radarr_mock.calls_to("GET", "/api/v3/movie/*")] == ["/api/v3/movie/1"]
    assert len(await rows(MediaFile)) == 4  # movie 1's file is still missing from this answer


async def test_library_sync_job_runs_single_item_and_full_syncs(
    job_runner: object,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: MediaManagement,
) -> None:
    await media_management(roots=[arr_library.media_root])
    sonarr = await add_connection("sonarr", sonarr_url)
    radarr = await add_connection("radarr", radarr_url)
    library_jobs.register()
    payloads = [
        LibrarySyncPayload(connection_id=sonarr.id, series_arr_id=2),
        LibrarySyncPayload(connection_id=radarr.id, movie_arr_id=4),
        LibrarySyncPayload(),
    ]
    results = []
    for payload in payloads:
        ref = await queue.enqueue(
            JobType.LIBRARY_SYNC, payload, title="sync", requested_by=RequestedBy.SYSTEM
        )
        job = await wait_status(ref.id, "completed", "failed", timeout=20)
        assert job.status == "completed", job.error_message
        results.append(job.result)
    assert [r["added"] for r in results if r] == [3, 2, 13]  # 13 = everything not synced yet

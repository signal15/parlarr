"""Title-based generation targets (02-contracts.md section 12, D-A12)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from parlarr.db.models.jobs import BlocklistEntry, Job
from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.jobs.payloads import Priority, RequestedBy
from parlarr.library import flags, targets
from parlarr.library.targets import LibraryGenerateRequest, display_title, resolve_targets

pytestmark = pytest.mark.anyio


@dataclass
class Seeded:
    movie: int
    series: int
    episodes: dict[tuple[int, int], int]  # (season, episode) -> episode id
    files: dict[str, int]  # name -> media file id


def path(name: str) -> str:
    return f"/media/{name}.mkv"


async def seed() -> Seeded:
    """An invented series (S01E01, a double episode S01E02-03, S02E01, S02E02 without a file)
    and an invented film."""
    connection = await store.create("sonarr", "S", True, {"baseUrl": "http://sonarr:8989"})
    async with session_scope() as session:
        series = Series(
            connection_id=connection.id,
            arr_id=1,
            title="Invented Show",
            sort_title="invented show",
            year=2020,
            path="/media/show",
            monitored=True,
            language_override="es",
            layout_override="column",
        )
        movie = Movie(
            connection_id=connection.id,
            arr_id=1,
            title="Invented Film",
            sort_title="invented film",
            year=2021,
            path="/media/film",
            monitored=True,
            has_file=True,
        )
        session.add_all([series, movie])
        await session.flush()
        files: dict[str, MediaFile] = {}
        for n, name in enumerate(("s01e01", "s01e02", "s02e01", "film"), start=1):
            files[name] = MediaFile(
                connection_id=connection.id,
                arr_file_id=n,
                kind="movie" if name == "film" else "episode",
                movie_id=movie.id if name == "film" else None,
                series_id=None if name == "film" else series.id,
                path=path(name),
                size=1,
            )
        session.add_all(files.values())
        await session.flush()
        layout = {
            (1, 1): "s01e01",
            (1, 2): "s01e02",
            (1, 3): "s01e02",
            (2, 1): "s02e01",
            (2, 2): None,
        }
        episodes = {}
        for (season, number), name in layout.items():
            episode = Episode(
                series_id=series.id,
                arr_id=season * 10 + number,
                season_number=season,
                episode_number=number,
                title=f"Part {number}",
                monitored=True,
                media_file_id=files[name].id if name else None,
            )
            session.add(episode)
            await session.flush()
            episodes[(season, number)] = episode.id
        return Seeded(movie.id, series.id, episodes, {k: v.id for k, v in files.items()})


def test_display_title() -> None:
    assert display_title("movie", "Invented Film", 2021) == "Invented Film (2021)"
    assert display_title("movie", "Invented Film", None) == "Invented Film"
    assert display_title("episode", "Invented Show", 2020, 1, 2, "Episode Title") == (
        "Invented Show S01E02 · Episode Title"
    )
    assert display_title("episode", "Invented Show", None, 10, 3) == "Invented Show S10E03"
    assert len(display_title("movie", "x" * 600, 2020)) == 512


def test_request_validates_language_and_sizes() -> None:
    assert LibraryGenerateRequest(language="French").language == "fr"
    with pytest.raises(ValidationError):
        LibraryGenerateRequest(language="Klingon")
    with pytest.raises(ValidationError):
        LibraryGenerateRequest(movie_ids=list(range(1001)))


async def test_resolve_targets(job_db: None) -> None:
    s = await seed()
    async with session_scope() as session:
        everything = await resolve_targets(
            LibraryGenerateRequest(series_ids=[s.series], movie_ids=[s.movie]), session
        )
        season_two = await resolve_targets(
            LibraryGenerateRequest(series_ids=[s.series], season_number=2), session
        )
        picked = await resolve_targets(
            LibraryGenerateRequest(
                episode_ids=[s.episodes[(1, 3)]],
                media_file_ids=[s.files["film"]],
                language="de",
                layout="inline",
            ),
            session,
        )
        unknown = await resolve_targets(LibraryGenerateRequest(movie_ids=[999]), session)
    assert [t.title for t in everything] == [
        "Invented Film (2021)",
        "Invented Show S01E01 · Part 1",
        "Invented Show S01E02 · Part 2",  # the double episode once, named after its first part
        "Invented Show S02E01 · Part 1",
    ]
    film, pilot = everything[0], everything[1]
    assert (film.title_kind, film.title_id, film.language, film.layout) == (
        "movie",
        s.movie,
        None,
        None,
    )
    assert (pilot.title_kind, pilot.title_id) == ("episode", s.episodes[(1, 1)])
    assert (pilot.language, pilot.layout) == ("es", "column")  # the series overrides
    assert [t.video_path for t in season_two] == [path("s02e01")]
    assert [(t.video_path, t.language, t.layout) for t in picked] == [
        (path("film"), "de", "inline"),
        (path("s01e02"), "de", "inline"),
    ]
    assert unknown == []


async def test_enqueue_targets_reports_blocklisted(job_db: None) -> None:
    s = await seed()
    async with session_scope() as session:
        found = await resolve_targets(LibraryGenerateRequest(series_ids=[s.series]), session)
        session.add(BlocklistEntry(video_path=path("s01e02"), language=None, reason="test"))
    options = {
        "language": None,
        "layout": None,
        "regenerate": False,
        "priority": Priority.LOW,
        "requested_by": RequestedBy.RULE,
    }
    first = await targets.enqueue_targets(found, respect_blocklist=True, **options)
    again = await targets.enqueue_targets(found, respect_blocklist=True, **options)
    assert len(first.jobs) == 2 and all(ref.created for ref in first.jobs)
    assert [(i.video_path, i.reason) for i in first.skipped] == [(path("s01e02"), "blocklisted")]
    assert [ref.created for ref in again.jobs] == [False, False]  # active duplicates
    async with session_scope() as session:
        jobs = list(await session.scalars(sa.select(Job).order_by(Job.id)))
    assert [(j.title, j.language, j.priority, j.requested_by) for j in jobs] == [
        ("Invented Show S01E01 · Part 1", "es", -10, "rule"),
        ("Invented Show S02E01 · Part 1", "es", -10, "rule"),
    ]
    assert jobs[0].payload["title_kind"] == "episode" and jobs[0].payload["layout"] == "column"


async def test_generate_rules(job_db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Series expansion skips blocklisted files; files chosen one by one run anyway; generated
    files are skipped unless regenerate, out-of-date files are enqueued with regenerate and a
    completed job without an output does not count as generated; priority HIGH for a single
    item."""
    s = await seed()
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=path("s01e01"), language=None, reason="test"))
        for name in ("s02e01", "s01e02"):
            session.add(
                GeneratedFile(
                    path=path(name) + ".fr.learn.ass",
                    video_path=path(name),
                    language="fr",
                    kind="ass",
                    layout="inline",
                    sha256="0" * 64,
                    size=1,
                    video_size=1,
                    video_mtime_ns=1,
                )
            )
        session.add(  # the film's output was deleted by hand: only its completed job remains
            Job(
                type="generate",
                lane="media",
                status="completed",
                payload={},
                video_path=path("film"),
                language="fr",
                title="done",
                requested_by="ui",
            )
        )
    # The files are not on disk: S02E01's output is up to date, S01E02-03's video changed.
    monkeypatch.setattr(flags, "_output_ok", lambda row, *_: row.video_path == path("s02e01"))
    bulk = await targets.generate(LibraryGenerateRequest(series_ids=[s.series], language="fr"))
    assert sorted((i.video_path, i.reason) for i in bulk.skipped) == [
        (path("s01e01"), "blocklisted"),
        (path("s02e01"), "already generated"),
    ]
    assert len(bulk.jobs) == 1  # S01E02-03
    single = await targets.generate(LibraryGenerateRequest(episode_ids=[s.episodes[(1, 1)]]))
    assert len(single.jobs) == 1 and single.skipped == []  # a manual request runs
    film = await targets.generate(LibraryGenerateRequest(movie_ids=[s.movie], language="fr"))
    assert len(film.jobs) == 1 and film.skipped == []
    again = await targets.generate(
        LibraryGenerateRequest(
            media_file_ids=[s.files["s02e01"]], language="fr", regenerate=True, priority=42
        )
    )
    assert len(again.jobs) == 1
    async with session_scope() as session:
        rows = {
            j.video_path: (j.priority, j.payload["regenerate"])
            for j in await session.scalars(sa.select(Job).where(Job.status == "queued"))
        }
    assert rows == {
        path("s01e02"): (0, True),
        path("s01e01"): (10, False),
        path("film"): (10, False),
        path("s02e01"): (42, True),
    }

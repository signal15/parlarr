"""The library's ``TitleOverrides`` lookup (PR-16): title overrides, the owning connection's
source priority and the original language reach ``resolve_language`` and
``effective_priority`` once ``library.jobs.register`` installs it."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import sqlalchemy as sa

from parlarr.db.models.library import Episode, MediaFile, Movie, Series
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.jobs.payloads import GeneratePayload
from parlarr.library import jobs as library_jobs
from parlarr.library import overrides
from parlarr.pipeline import select
from parlarr.pipeline.language import resolve_language
from parlarr.pipeline.select import TitleOverrides, effective_priority
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.sections.sources import SourceKind, SourcePriorityItem
from parlarr.sources.models import ProbeResult

pytestmark = pytest.mark.anyio

FILM = "/media/movies/Invented Film (2021)/Invented Film (2021).mkv"
EPISODE = "/media/tv/Invented Show/Invented Show - S01E01.mkv"
DEFAULT = [SourcePriorityItem(kind=SourceKind.EMBEDDED, enabled=True)]
LEARNING = LanguagesSettings.model_validate(
    {"native_language": "en", "learning_languages": [{"code": "es"}, {"code": "fr"}]}
)


def item(kind: str, enabled: bool = True) -> SourcePriorityItem:
    return SourcePriorityItem(kind=SourceKind(kind), enabled=enabled)


@pytest.fixture(autouse=True)
def _restore_lookup() -> Iterator[None]:
    before = select._lookup
    yield
    select.set_title_override_lookup(before)


async def seed() -> tuple[int, int]:
    """An invented film (Spanish original) on a Radarr connection with a source priority
    override, and an invented series episode file on a Sonarr connection without one."""
    radarr = await store.create(
        "radarr",
        "Radarr",
        True,
        {
            "baseUrl": "http://radarr:7878",
            "sourcePriorityOverride": [{"kind": "whisper", "enabled": True}],
        },
    )
    sonarr = await store.create("sonarr", "Sonarr", True, {"baseUrl": "http://sonarr:8989"})
    async with session_scope() as session:
        movie = Movie(
            connection_id=radarr.id,
            arr_id=1,
            title="Invented Film",
            sort_title="invented film",
            year=2021,
            path="/media/movies/Invented Film (2021)",
            original_language="es",
            monitored=True,
            has_file=True,
        )
        series = Series(
            connection_id=sonarr.id,
            arr_id=1,
            title="Invented Show",
            sort_title="invented show",
            year=2020,
            path="/media/tv/Invented Show",
            original_language="de",
            monitored=True,
            language_override="fr",
            layout_override="column",
            source_priority_override=[{"kind": "sidecar", "enabled": True}],
        )
        session.add_all([movie, series])
        await session.flush()
        film = MediaFile(
            connection_id=radarr.id,
            arr_file_id=1,
            kind="movie",
            movie_id=movie.id,
            path=FILM,
            size=1,
        )
        ep_file = MediaFile(
            connection_id=sonarr.id,
            arr_file_id=2,
            kind="episode",
            series_id=series.id,
            path=EPISODE,
            size=1,
        )
        session.add_all([film, ep_file])
        await session.flush()
        session.add(
            Episode(
                series_id=series.id,
                arr_id=10,
                season_number=1,
                episode_number=1,
                monitored=True,
                media_file_id=ep_file.id,
            )
        )
        return movie.id, series.id


def silent(path: str) -> ProbeResult:
    return ProbeResult(
        video_path=path, size=1, mtime_ns=1, duration_ms=1, format_name=None, tracks=[], sidecars=[]
    )


async def test_lookup_reads_title_connection_and_original_language(job_db: None) -> None:
    movie_id, _ = await seed()
    async with session_scope() as session:
        assert await overrides.lookup("/media/elsewhere.mkv", session) == TitleOverrides()
        film = await overrides.lookup(FILM, session)
        episode = await overrides.lookup(EPISODE, session)
    assert film == TitleOverrides(
        original_language="es",
        connection_priority=[item("whisper")],
        title="Invented Film (2021)",
    )
    assert episode == TitleOverrides(
        language_override="fr",
        original_language="de",
        layout_override="column",
        title_priority=[item("sidecar")],
        connection_priority=None,
        title="Invented Show S01E01",
    )
    # A hand-edited, unreadable priority list counts as no override.
    async with session_scope() as session:
        movie = await session.get(Movie, movie_id)
        assert movie is not None
        movie.source_priority_override = [{"kind": "telepathy"}]
        movie.layout_override = "sideways"
    async with session_scope() as session:
        film = await overrides.lookup(FILM, session)
    assert (film.title_priority, film.layout_override) == (None, None)


async def test_lookup_names_the_title_for_prompts_never_the_file(job_db: None) -> None:
    """Issue #9: a multi-episode file is named after its first episode, a file whose episode is
    not synced yet after its series; the title never carries the file name."""
    _, series_id = await seed()
    double = "/media/tv/Invented Show/show.s01e03-e04.mkv"
    unsynced = "/media/tv/Invented Show/show.s02e01.mkv"
    async with session_scope() as session:
        series = await session.get(Series, series_id)
        assert series is not None
        files = [
            MediaFile(
                connection_id=series.connection_id,
                arr_file_id=n,
                kind="episode",
                series_id=series_id,
                path=path,
                size=1,
            )
            for n, path in ((3, double), (4, unsynced))
        ]
        session.add_all(files)
        await session.flush()
        session.add_all(
            Episode(
                series_id=series_id,
                arr_id=arr_id,
                season_number=1,
                episode_number=number,
                monitored=True,
                media_file_id=files[0].id,
            )
            for arr_id, number in ((14, 4), (13, 3))
        )
    async with session_scope() as session:
        found = await overrides.lookup_many([double, unsynced, FILM], session)
    assert {path: o.title for path, o in found.items()} == {
        double: "Invented Show S01E03",
        unsynced: "Invented Show",
        FILM: "Invented Film (2021)",
    }


async def test_registered_lookup_drives_resolve_language_and_effective_priority(
    job_db: None,
) -> None:
    movie_id, _ = await seed()
    library_jobs.register()
    assert select._lookup is overrides.lookup
    async with session_scope() as session:
        # Film: the original language (a learning language), then the connection's priority.
        film = GeneratePayload(video_path=FILM)
        assert (await resolve_language(film, silent(FILM), LEARNING, session)).code == "es"
        assert await effective_priority(FILM, session, DEFAULT) == [item("whisper")]
        # Episode: the title's language override and its own priority win.
        show = GeneratePayload(video_path=EPISODE)
        assert (await resolve_language(show, silent(EPISODE), LEARNING, session)).code == "fr"
        assert await effective_priority(EPISODE, session, DEFAULT) == [item("sidecar")]
        # A request's language still wins over every override.
        forced = GeneratePayload(video_path=EPISODE, language="es")
        assert (await resolve_language(forced, silent(EPISODE), LEARNING, session)).code == "es"
        # Files outside the library fall back to the global order.
        assert await effective_priority("/media/x.mkv", session, DEFAULT) == DEFAULT
    async with session_scope() as session:
        await session.execute(
            sa.update(Movie)
            .where(Movie.id == movie_id)
            .values(
                language_override="fr",
                source_priority_override=[{"kind": "embedded", "enabled": False}],
            )
        )
    async with session_scope() as session:
        film = GeneratePayload(video_path=FILM)
        assert (await resolve_language(film, silent(FILM), LEARNING, session)).code == "fr"
        assert await effective_priority(FILM, session, DEFAULT) == [item("embedded", False)]

"""Flags and badge data (spec section 7 "Flagging", 02-contracts.md section 12)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.db.models.jobs import BlocklistEntry
from parlarr.db.models.pipeline import CueSet
from parlarr.db.session import session_scope
from parlarr.library.flags import GenerationStatus, TextTrackStatus, compute_flags
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import make_job, put_settings
from tests.plugins.recommendations import Library, add_output, make_library, store_probe, touch

pytestmark = pytest.mark.anyio


async def flags_of(kind: str, id: int):  # type: ignore[no-untyped-def]
    async with session_scope() as session:
        return (await compute_flags([(kind, id)], session))[(kind, id)]  # type: ignore[list-item]


@pytest.mark.parametrize(
    ("track", "verdicts", "expected"),
    [
        ("full", True, TextTrackStatus.FULL),
        ("forced", True, TextTrackStatus.FORCED_ONLY),
        ("image", True, TextTrackStatus.IMAGE_ONLY),
        ("none", True, TextTrackStatus.NONE),
        ("full", False, TextTrackStatus.FULL),  # no stored verdicts: metadata-only gate
        ("forced", False, TextTrackStatus.FORCED_ONLY),
        (None, True, TextTrackStatus.UNKNOWN),  # never probed
    ],
)
async def test_text_track_status_table(
    library: Library, track: str | None, verdicts: bool, expected: TextTrackStatus
) -> None:
    movie, media = await library.movie("Invented Film")
    assert media
    if track is not None:
        await store_probe(Path(media.path), track=track, verdicts=verdicts)  # type: ignore[arg-type]
    flags = await flags_of("movie", movie)
    assert flags.text_track is expected
    assert flags.needs_whisper is (
        expected in (TextTrackStatus.NONE, TextTrackStatus.FORCED_ONLY, TextTrackStatus.IMAGE_ONLY)
    )


@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        ("nothing", GenerationStatus.NONE),
        ("queued", GenerationStatus.QUEUED),
        ("paused", GenerationStatus.QUEUED),
        ("running", GenerationStatus.RUNNING),
        ("output", GenerationStatus.GENERATED),
        ("output_video_changed", GenerationStatus.OUT_OF_DATE),
        ("output_missing", GenerationStatus.OUT_OF_DATE),
        ("output_modified", GenerationStatus.OUT_OF_DATE),
        ("output_cues_edited", GenerationStatus.OUT_OF_DATE),
        ("failed", GenerationStatus.FAILED),
        ("completed_without_output", GenerationStatus.NONE),
    ],
)
async def test_generation_status_table(
    library: Library, setup: str, expected: GenerationStatus
) -> None:
    movie, media = await library.movie("Invented Film")
    assert media
    video = Path(media.path)
    if setup in ("queued", "paused", "running", "failed", "completed_without_output"):
        status = "completed" if setup == "completed_without_output" else setup
        await make_job(status, type="generate", lane="media", video_path=media.path, language="fr")
    if setup.startswith("output"):
        output = await add_output(video)
        if setup == "output_video_changed":
            touch(video)
        elif setup == "output_missing":
            Path(output.path).unlink()
        elif setup == "output_modified":
            Path(output.path).write_text("edited by hand, longer than before\n", encoding="utf-8")
        elif setup == "output_cues_edited":
            async with session_scope() as session:
                cue_set = CueSet(
                    video_path=media.path,
                    language="fr",
                    source_kind="embedded",
                    source_detail={},
                    cue_count=1,
                    is_current=True,
                    rendered_at=datetime(2026, 1, 1, tzinfo=UTC),
                    edited_at=datetime(2026, 1, 2, tzinfo=UTC),
                )
                session.add(cue_set)
                await session.flush()
                row = await session.merge(output)
                row.cue_set_id = cue_set.id
    flags = await flags_of("movie", movie)
    assert flags.generation is expected
    assert (flags.last_generated_at is not None) is setup.startswith("output")


async def test_foreign_and_learning_language(library: Library) -> None:
    english, _ = await library.movie("Invented English Film", language="en", audio=["en"])
    japanese, _ = await library.movie("Invented Japanese Film", language="ja", audio=["ja"])
    dubbed, _ = await library.movie("Invented Dub", language="en", audio=["en", "es"])
    unknown, _ = await library.movie("Invented Unknown", language=None, audio=[])
    french, _ = await library.movie("Invented French Film", language="fr")
    native = await flags_of("movie", english)
    assert (native.foreign, native.learning_language) == (False, None)
    assert (await flags_of("movie", japanese)).foreign is True  # flagged, but no learning match
    assert (await flags_of("movie", japanese)).learning_language is None
    assert (await flags_of("movie", dubbed)).learning_language == "es"  # audio includes Spanish
    assert (await flags_of("movie", dubbed)).audio_languages == ["en", "es"]
    assert (await flags_of("movie", unknown)).foreign is False
    assert (await flags_of("movie", french)).learning_language == "fr"
    await put_settings("languages", flagAudioLanguages=False)
    assert (await flags_of("movie", dubbed)).learning_language is None


async def test_language_override_is_the_effective_language(library: Library) -> None:
    movie, _ = await library.movie("Invented Film", language="en", audio=["en"])
    async with session_scope() as session:
        from parlarr.db.models.library import Movie

        row = await session.get(Movie, movie)
        assert row
        row.language_override = "fr"
    flags = await flags_of("movie", movie)
    assert (flags.foreign, flags.learning_language) == (True, "fr")


@pytest.mark.parametrize(("language", "blocked"), [("fr", True), (None, True), ("es", False)])
async def test_blocklisted(library: Library, language: str | None, blocked: bool) -> None:
    movie, media = await library.movie("Invented Film")
    assert media
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=media.path, language=language, reason="invented"))
    assert (await flags_of("movie", movie)).blocklisted is blocked


async def test_series_aggregates_its_files(library: Library) -> None:
    added = datetime(2026, 1, 1, tzinfo=UTC)
    series, files = await library.series(
        "Invented Show", [(1, 1, added), (1, 2, added), (1, 3, added), (2, 1, added)]
    )
    await store_probe(Path(files[(1, 1)].path), track="forced")
    await store_probe(Path(files[(1, 2)].path), track="full")
    await add_output(Path(files[(1, 1)].path))
    out_of_date = await add_output(Path(files[(1, 2)].path))
    touch(Path(out_of_date.video_path))
    await make_job("running", type="generate", lane="media", video_path=files[(1, 3)].path)
    flags = await flags_of("series", series)
    assert flags.text_track is TextTrackStatus.FULL  # best across files
    assert flags.needs_whisper is False
    assert flags.generation is GenerationStatus.OUT_OF_DATE  # worst of the tracked files
    assert flags.file_counts == {
        "none": 1,
        "queued": 0,
        "running": 1,
        "generated": 1,
        "out_of_date": 1,
        "failed": 0,
    }
    assert flags.last_generated_at is not None and flags.blocklisted is False
    movie, _ = await library.movie("Invented Film")
    assert (await flags_of("movie", movie)).file_counts is None


async def test_movie_without_file(library: Library) -> None:
    movie, _ = await library.movie("Invented Film", with_file=False)
    flags = await flags_of("movie", movie)
    assert (flags.text_track, flags.generation, flags.blocklisted) == (
        TextTrackStatus.UNKNOWN,
        GenerationStatus.NONE,
        False,
    )


async def test_acceptance3_video_mtime_change_marks_output_out_of_date(
    app: FastAPI, setup_done: SetupDone, tmp_path: Path
) -> None:
    """Acceptance 3: changing a video's mtime marks its output out of date in the flags and in
    the list filter."""
    library = await make_library(tmp_path / "media")
    movie, media = await library.movie("Invented Film")
    other, _ = await library.movie("Invented Other Film")
    assert media
    await add_output(Path(media.path))
    client: httpx2.AsyncClient
    async with make_client(app, api_key=setup_done.api_key) as client:

        async def listed(generation: str) -> list[int]:
            response = await client.get("/api/v1/movies", params={"generation": generation})
            assert response.status_code == 200, response.text
            return [r["id"] for r in response.json()["records"]]

        assert await listed("generated") == [movie]
        assert await listed("out_of_date") == []
        touch(Path(media.path))
        assert await listed("out_of_date") == [movie]
        assert await listed("generated") == []
        detail = (await client.get(f"/api/v1/movies/{movie}")).json()
        assert detail["flags"]["generation"] == "out_of_date"
        page = (await client.get("/api/v1/movies", params={"flag": "learning"})).json()
        assert {r["id"] for r in page["records"]} == {movie, other}
        assert page["totalRecords"] == 2


async def test_library_filters_and_last_generated_sort(
    app: FastAPI, setup_done: SetupDone, tmp_path: Path
) -> None:
    library = await make_library(tmp_path / "media")
    french, french_file = await library.movie("Invented French Film")
    english, _ = await library.movie("Invented English Film", language="en", audio=["en"])
    japanese, japanese_file = await library.movie(
        "Invented Japanese Film", language="ja", audio=["ja"]
    )
    assert french_file and japanese_file
    await store_probe(Path(french_file.path), track="full")
    await store_probe(Path(japanese_file.path), track="image", language="ja", audio=["ja"])
    await add_output(Path(french_file.path))
    series, files = await library.series("Invented Show", [(1, 1, None), (1, 2, None)])
    await make_job("queued", type="generate", lane="media", video_path=files[(1, 2)].path)
    async with make_client(app, api_key=setup_done.api_key) as client:

        async def ids(path: str, **params: str) -> list[int]:
            response = await client.get(path, params=params)
            assert response.status_code == 200, response.text
            return [r["id"] for r in response.json()["records"]]

        assert await ids("/api/v1/movies", flag="foreign") == [french, japanese]
        assert await ids("/api/v1/movies", flag="learning") == [french]
        assert await ids("/api/v1/movies", textTrack="full") == [french]
        assert await ids("/api/v1/movies", textTrack="image_only") == [japanese]
        assert await ids("/api/v1/movies", textTrack="unknown") == [english]
        assert await ids("/api/v1/movies", generation="none") == [english, japanese]
        assert await ids("/api/v1/movies", sortKey="lastGeneratedAt", sortDirection="desc") == [
            french,
            english,
            japanese,
        ]
        assert await ids("/api/v1/series", generation="queued") == [series]
        bad = await client.get("/api/v1/movies", params={"textTrack": "nope"})
        assert (bad.status_code, bad.json()["code"]) == (422, "validation_error")
        detail = (await client.get(f"/api/v1/series/{series}")).json()
        assert [e["generation"] for e in detail["episodes"]] == ["none", "queued"]
        assert detail["flags"]["fileCounts"]["queued"] == 1

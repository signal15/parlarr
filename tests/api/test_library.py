"""Library endpoints over HTTP (02-contracts.md section 13.1, PR-12)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.jobs import BlocklistEntry, Job
from parlarr.db.models.library import MediaFile, Series
from parlarr.db.models.pipeline import GeneratedFile
from parlarr.db.session import session_scope
from parlarr.integrations.connections import store
from parlarr.library import flags
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import add_connection
from tests.plugins.jobs import wait_status

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def synced(
    client: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    sonarr_url: str,
    radarr_url: str,
    media_management: Callable[..., Awaitable[None]],
) -> httpx2.AsyncClient:
    """One Sonarr and one Radarr connection, synced through POST /library/sync."""
    await media_management(roots=[arr_library.media_root])
    await add_connection("sonarr", sonarr_url)
    await add_connection("radarr", radarr_url)
    response = await client.post("/api/v1/library/sync", json={"full": True})
    assert response.status_code == 200, response.text
    job = await wait_status(response.json()["id"], "completed", "failed", timeout=20)
    assert job.status == "completed", job.error_message
    return client


async def test_library_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in (
            ("GET", "/api/v1/movies"),
            ("GET", "/api/v1/movies/1"),
            ("GET", "/api/v1/series"),
            ("GET", "/api/v1/series/1"),
            ("GET", "/api/v1/library/search?term=a"),
            ("POST", "/api/v1/library/sync"),
            ("POST", "/api/v1/library/generate"),
        ):
            response = await anon.request(method, path, json={} if method == "POST" else None)
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized"), path


async def test_sync_job_and_scheduled_task(synced: httpx2.AsyncClient) -> None:
    tasks = {t["name"]: t for t in (await synced.get("/api/v1/system/tasks")).json()}
    assert (tasks["library_sync"]["jobType"], tasks["library_sync"]["intervalMinutes"]) == (
        "library_sync",
        360,
    )
    async with session_scope() as session:
        job = await session.scalar(sa.select(Job).where(Job.type == "library_sync"))
    assert job and job.title == "Full library sync" and job.result
    assert job.result["added"] == 2 + 5 + 3 + 8 and job.result["errors"] == []
    missing = await synced.post("/api/v1/library/sync", json={"connectionId": 999})
    assert missing.status_code == 404
    one = await synced.post("/api/v1/library/sync", json={"connectionId": 1})
    assert one.status_code == 200
    done = await wait_status(one.json()["id"], "completed", "failed", timeout=20)
    assert done.title == "Library sync: Sonarr" and done.result == {
        "added": 0,
        "updated": 0,
        "removed": 0,
        "errors": [],
    }
    sonarr = (await store.get(1)).config.model_dump(by_alias=True, exclude={"api_key"})
    await store.update(1, name="Sonarr", enabled=False, config=sonarr)
    disabled = await synced.post("/api/v1/library/sync", json={"connectionId": 1})
    assert (disabled.status_code, disabled.json()["code"]) == (422, "validation_error")
    assert "disabled" in disabled.json()["message"]


async def test_movies_page_filters_and_sorting(synced: httpx2.AsyncClient) -> None:
    page = (await synced.get("/api/v1/movies")).json()
    assert (page["page"], page["pageSize"], page["totalRecords"]) == (1, 50, 5)
    huge = await synced.get("/api/v1/movies", params={"connectionId": 2**70})
    assert (huge.status_code, huge.json()["code"]) == (422, "validation_error")
    huge = await synced.post("/api/v1/library/generate", json={"movieIds": [2**70]})
    assert (huge.status_code, huge.json()["code"]) == (422, "validation_error")
    titles = [m["title"] for m in page["records"]]
    assert titles == [
        "Belaya Lodka",
        "Der Kleine Uhrmacher",
        "El Faro de Papel",
        "Le Dernier Croissant",
        "The Quiet Lighthouse",
    ]
    croissant = page["records"][3]
    assert croissant["posterUrl"] == f"/mediacover/movie/{croissant['id']}/poster"
    assert (croissant["originalLanguage"], croissant["effectiveLanguage"]) == ("fr", "fr")
    assert croissant["file"]["audioLanguages"] == ["fr"] and croissant["hasFile"] is True
    assert croissant["flags"]["foreign"] is True and croissant["sourcePriorityOverride"] is None
    assert croissant["tags"] == ["learn"] and croissant["qualityProfile"] == "HD-1080p"

    async def titles_for(**params: object) -> list[str]:
        response = await synced.get("/api/v1/movies", params=params)
        assert response.status_code == 200, response.text
        return [m["title"] for m in response.json()["records"]]

    assert await titles_for(search="CROISS") == ["Le Dernier Croissant"]
    assert await titles_for(search="%") == []  # LIKE wildcards are literal
    assert await titles_for(language="Spanish") == ["El Faro de Papel"]
    assert await titles_for(connectionId=999) == []
    assert (await titles_for(sortKey="year", sortDirection="desc"))[0] == "Le Dernier Croissant"
    assert await titles_for(pageSize=2, page=3) == ["The Quiet Lighthouse"]
    assert len(await titles_for(monitored="true")) == 5
    bad_sort = await synced.get("/api/v1/movies", params={"sortKey": "nope"})
    assert bad_sort.status_code == 400
    bad_language = await synced.get("/api/v1/movies", params={"language": "Klingon"})
    assert bad_language.status_code == 422


async def test_movie_detail_lists_jobs_and_cost(synced: httpx2.AsyncClient) -> None:
    movie = (await synced.get("/api/v1/movies", params={"search": "croissant"})).json()["records"][
        0
    ]
    response = await synced.post("/api/v1/library/generate", json={"movieIds": [movie["id"]]})
    assert len(response.json()["jobs"]) == 1
    async with session_scope() as session:
        await session.execute(
            sa.update(Job).where(Job.type == "generate").values(cost_microusd=1_500_000)
        )
    detail = (await synced.get(f"/api/v1/movies/{movie['id']}")).json()
    generate = [j["title"] for j in detail["jobs"] if j["type"] == "generate"]  # probes too (PR-17)
    assert generate == ["Le Dernier Croissant (2022)"]
    assert detail["costUsd"] == 1.5 and detail["file"]["id"] == movie["file"]["id"]
    assert (await synced.get("/api/v1/movies/999")).status_code == 404


async def test_series_page_and_detail(
    synced: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = (
        await synced.get(
            "/api/v1/series", params={"sortKey": "episodeFileCount", "sortDirection": "desc"}
        )
    ).json()
    assert [(s["title"], s["seasonCount"], s["episodeFileCount"]) for s in page["records"]] == [
        ("Les Escargots de Minuit", 1, 2),
        ("Tokyo Bento Club", 1, 1),
    ]
    escargots = page["records"][0]
    assert escargots["network"] == "Invented Network" and escargots["rating"] == 7.6
    async with session_scope() as session:
        pilot = await session.scalar(sa.select(MediaFile).where(MediaFile.arr_file_id == 1101))
        assert pilot
        session.add(
            Job(
                type="generate",
                lane="media",
                status="completed",
                payload={},
                video_path=pilot.path,
                language="fr",
                title="t",
                requested_by="ui",
                cost_microusd=250_000,
            )
        )
        session.add(  # the pilot's registered output (the files are not on disk: stat is patched)
            GeneratedFile(
                path=pilot.path + ".fr.learn.ass",
                video_path=pilot.path,
                language="fr",
                kind="ass",
                layout="inline",
                sha256="0" * 64,
                size=1,
                video_size=1,
                video_mtime_ns=1,
            )
        )
    monkeypatch.setattr(flags, "_output_ok", lambda *_: True)
    detail = (await synced.get(f"/api/v1/series/{escargots['id']}")).json()
    assert detail["seasons"] == [
        {
            "seasonNumber": 1,
            "monitored": True,
            "episodeCount": 2,
            "fileCount": 2,
            "generatedCount": 1,
        }
    ]
    assert [(e["seasonNumber"], e["episodeNumber"], e["title"]) for e in detail["episodes"]] == [
        (1, 1, "La Pluie"),
        (1, 2, "Le Phare"),
    ]
    assert detail["episodes"][0]["file"]["path"] == pilot.path
    assert detail["episodes"][0]["generation"] == "generated" and detail["costUsd"] == 0.25
    assert (await synced.get("/api/v1/series/999")).status_code == 404


async def test_search(synced: httpx2.AsyncClient) -> None:
    response = await synced.get("/api/v1/library/search", params={"term": "de", "limit": 3})
    assert [(r["kind"], r["title"]) for r in response.json()] == [
        ("movie", "Der Kleine Uhrmacher"),
        ("movie", "El Faro de Papel"),
        ("movie", "Le Dernier Croissant"),
    ]
    tokyo = (await synced.get("/api/v1/library/search", params={"term": "bento"})).json()
    assert tokyo[0]["kind"] == "series" and tokyo[0]["posterUrl"].startswith("/mediacover/series/")
    assert (await synced.get("/api/v1/library/search", params={"term": ""})).status_code == 422


async def test_generate_skips_files_whose_outputs_cannot_be_written(
    synced: httpx2.AsyncClient,
) -> None:
    """Issue #121: a user file where the output would go is reported in ``skipped`` before any
    job is queued (no transcription or LLM spend)."""
    async with session_scope() as session:
        media = await session.scalar(sa.select(MediaFile).where(MediaFile.kind == "movie"))
        assert media and media.movie_id
    video = Path(media.path).resolve()
    user = video.with_name(f"{video.stem}.fr.learn.ass")
    user.write_bytes(b"the user's own subtitle")
    response = await synced.post(
        "/api/v1/library/generate", json={"movieIds": [media.movie_id], "language": "fr"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["jobs"] == []
    assert [s["videoPath"] for s in body["skipped"]] == [media.path]
    assert "was not written by Parlarr" in body["skipped"][0]["reason"]
    assert user.read_bytes() == b"the user's own subtitle"


async def test_generate_for_a_series_skips_blocklisted_files(synced: httpx2.AsyncClient) -> None:
    """Acceptance 6: one generate job per episode file; blocklisted ones reported in skipped."""
    async with session_scope() as session:
        series = await session.scalar(sa.select(Series).where(Series.arr_id == 1))
        assert series
        files = list(
            await session.scalars(sa.select(MediaFile).where(MediaFile.series_id == series.id))
        )
        session.add(BlocklistEntry(video_path=files[1].path, language=None, reason="test"))
    response = await synced.post(
        "/api/v1/library/generate", json={"seriesIds": [series.id], "language": "fr"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["jobs"]) == 1 and body["jobs"][0]["created"] is True
    assert body["skipped"] == [{"videoPath": files[1].path, "reason": "blocklisted"}]
    async with session_scope() as session:
        job = await session.get(Job, body["jobs"][0]["id"])
    assert job and (job.type, job.video_path, job.language) == ("generate", files[0].path, "fr")
    assert job.title == "Les Escargots de Minuit S01E01 · La Pluie" and job.priority == 0  # bulk
    empty = await synced.post("/api/v1/library/generate", json={})
    assert empty.json() == {"jobs": [], "skipped": []}

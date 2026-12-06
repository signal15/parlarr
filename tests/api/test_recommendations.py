"""GET /api/v1/recommendations over HTTP (02-contracts.md section 13.1, PR-17)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.jobs import workers
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import wait_status
from tests.plugins.recommendations import Library, add_output, make_library, store_probe, touch

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def recommended(
    client: httpx2.AsyncClient, tmp_path: Path
) -> tuple[httpx2.AsyncClient, Library, dict[str, int]]:
    """Three recommendable titles (a French film, a Spanish film, a French series), an English
    film that is not, and a finished refresh task run."""
    library = await make_library(tmp_path / "media")
    ids: dict[str, int] = {}
    ids["french"], _ = await library.movie("Invented French Film", rating=8.5, votes=40_000)
    ids["spanish"], _ = await library.movie("Invented Spanish Film", language="es", audio=["es"])
    ids["english"], _ = await library.movie("Invented English Film", language="en", audio=["en"])
    ids["series"], _ = await library.series("Invented Show", [(1, 1, None), (1, 2, None)])
    for path in library.root.glob("*.mkv"):
        language = "es" if "Spanish" in path.name else "en" if "English" in path.name else "fr"
        await store_probe(path, track="full", language=language, audio=[language])
    response = await client.post("/api/v1/system/tasks/recommendations_refresh/run")
    assert response.status_code == 200, response.text
    job = await wait_status(response.json()["id"], "completed", "failed")
    assert job.status == "completed", job.error_message
    return client, library, ids


async def page(client: httpx2.AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get("/api/v1/recommendations", params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def test_recommendations_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.get("/api/v1/recommendations")
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_ranked_list_with_explanations_and_filters(
    recommended: tuple[httpx2.AsyncClient, Library, dict[str, int]],
) -> None:
    client, library, ids = recommended
    listed = await page(client)
    assert listed["totalRecords"] == 3
    records = listed["records"]
    assert [r["score"] for r in records] == sorted((r["score"] for r in records), reverse=True)
    french = next(r for r in records if r["titleId"] == ids["french"] and r["titleKind"] == "movie")
    assert (french["title"], french["year"], french["language"]) == (
        "Invented French Film (2021)",
        2021,
        "fr",
    )
    assert french["posterUrl"] == f"/mediacover/movie/{ids['french']}/poster"
    assert [f["name"] for f in french["factors"]] == [
        "language",
        "source_quality",
        "cost",
        "popularity",
        "audio_language",
    ]
    assert all(f["explanation"] and f["maxPoints"] >= f["points"] for f in french["factors"])
    assert french["flags"]["textTrack"] == "full" and french["flags"]["generation"] == "none"
    spanish = next(r for r in records if r["titleId"] == ids["spanish"])
    assert spanish["factors"][0]["points"] == 25  # learning language #2
    assert {r["titleKind"] for r in (await page(client, kind="series"))["records"]} == {"series"}
    assert [r["language"] for r in (await page(client, language="Spanish"))["records"]] == ["es"]
    low = min(r["score"] for r in records)
    assert (await page(client, minScore=low + 0.01))["totalRecords"] == 2
    assert (await page(client, connectionId=library.sonarr_id))["totalRecords"] == 1
    assert (await page(client, pageSize=1, page=2))["records"][0]["id"] == records[1]["id"]
    bad = await client.get("/api/v1/recommendations", params={"language": "Klingonish"})
    assert (bad.status_code, bad.json()["code"]) == (422, "validation_error")
    bad = await client.get("/api/v1/recommendations", params={"sortKey": "title"})
    assert (bad.status_code, bad.json()["code"]) == (400, "bad_request")
    bad = await client.get("/api/v1/recommendations", params={"kind": "episode"})
    assert bad.status_code == 422
    bad = await client.get("/api/v1/recommendations", params={"connectionId": 2**70})
    assert (bad.status_code, bad.json()["code"]) == (422, "validation_error")


async def test_lesson10_recommendation_includes_cost_estimate(
    recommended: tuple[httpx2.AsyncClient, Library, dict[str, int]],
) -> None:
    """Spec lesson 10: every recommendation shows its estimate before anything runs."""
    client, _, ids = recommended
    records = (await page(client))["records"]
    film = next(r for r in records if r["titleId"] == ids["french"] and r["titleKind"] == "movie")
    estimate = film["estimate"]
    assert estimate["cueCount"] == 900 and estimate["sourceKind"] == "embedded"
    assert 0 < estimate["lowUsd"] < estimate["costUsd"] < estimate["highUsd"]
    assert estimate["durationSeconds"] > 0
    cost = next(f for f in film["factors"] if f["name"] == "cost")
    assert f"${estimate['costUsd']:.2f}" in cost["explanation"]
    series = next(r for r in records if r["titleKind"] == "series")
    assert series["estimate"]["cueCount"] == 2 * 900  # sum over the open episode files


async def test_acceptance6_one_click_generate_shows_queued(
    recommended: tuple[httpx2.AsyncClient, Library, dict[str, int]],
) -> None:
    """Acceptance 6: Generate from the page enqueues (NORMAL priority, the recommendation's
    language) and the row then shows "queued"."""
    client, _, ids = recommended
    await workers.stop()  # keep the job queued so the row can be checked
    response = await client.post(
        "/api/v1/library/generate",
        json={"movieIds": [ids["french"]], "language": "fr", "priority": 0},
    )
    assert response.status_code == 200, response.text
    [ref] = response.json()["jobs"]
    assert ref["created"] and ref["status"] == "queued"
    records = (await page(client))["records"]
    film = next(r for r in records if r["titleId"] == ids["french"] and r["titleKind"] == "movie")
    assert film["flags"]["generation"] == "queued"


async def test_out_of_date_recommendation_generates_with_regenerate(
    recommended: tuple[httpx2.AsyncClient, Library, dict[str, int]],
) -> None:
    """An out-of-date title is recommended, and its Generate (``onlyMissing``) queues one job
    that may replace the stale output."""
    client, library, ids = recommended
    await workers.stop()
    [video] = library.root.glob("Invented French Film*.mkv")
    await add_output(video)
    touch(video)
    async with session_scope() as session:  # the job that wrote the output, now stale
        session.add(
            Job(
                type="generate",
                lane="media",
                status="completed",
                payload={},
                video_path=str(video),
                language="fr",
                title="done",
                requested_by="ui",
            )
        )
    records = (await page(client))["records"]
    film = next(r for r in records if r["titleId"] == ids["french"] and r["titleKind"] == "movie")
    assert film["flags"]["generation"] == "out_of_date"
    response = await client.post(
        "/api/v1/library/generate",
        json={"movieIds": [ids["french"]], "language": "fr", "onlyMissing": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["skipped"] == [] and [j["created"] for j in body["jobs"]] == [True]
    async with session_scope() as session:
        job = await session.get(Job, body["jobs"][0]["id"])
        assert job is not None and job.payload["regenerate"] is True
    records = (await page(client))["records"]
    film = next(r for r in records if r["titleId"] == ids["french"] and r["titleKind"] == "movie")
    assert film["flags"]["generation"] == "queued"

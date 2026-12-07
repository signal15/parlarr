"""POST /api/v1/estimate over HTTP (02-contracts.md section 13.1, PR-17; spec lesson 10)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.db.models.jobs import BlocklistEntry
from parlarr.db.session import session_scope
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings
from tests.plugins.recommendations import add_output, make_library, store_probe

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_estimate_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.post("/api/v1/estimate", json={})
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_estimate_titles_and_paths(client: httpx2.AsyncClient, tmp_path: Path) -> None:
    library = await make_library(tmp_path / "media")
    movie, film = await library.movie("Invented Film")
    series, files = await library.series("Invented Show", [(1, 1, None), (1, 2, None)])
    assert film
    await store_probe(Path(film.path), track="full", cue_count=1000)
    loose = library.video("Invented Loose File")
    response = await client.post(
        "/api/v1/estimate",
        json={"movieIds": [movie], "seriesIds": [series], "videoPaths": [str(loose)]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(i["title"], i["estimate"]["cueCount"]) for i in body["items"]] == [
        ("Invented Film (2021)", 1000),
        ("Invented Show S01E01 · Invented episode 1", 350),
        ("Invented Show S01E02 · Invented episode 2", 350),
        ("Invented Loose File", 1400),  # no probe, no runtime: the default
    ]
    assert body["items"][0]["videoPath"] == film.path
    assert body["totalCostUsd"] == pytest.approx(
        sum(i["estimate"]["costUsd"] for i in body["items"])
    )
    assert body["totalSeconds"] == sum(i["estimate"]["durationSeconds"] for i in body["items"])
    episode = next(iter(files.values()))
    only = await client.post(
        "/api/v1/estimate", json={"videoPaths": [episode.path], "language": "es"}
    )
    assert [i["title"] for i in only.json()["items"]] == [Path(episode.path).stem]
    empty = (await client.post("/api/v1/estimate", json={})).json()
    assert (empty["items"], empty["totalCostUsd"], empty["totalSeconds"]) == ([], 0.0, 0)


async def test_only_missing_estimates_the_files_generate_would_enqueue(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    """A partly generated series: the generated and blocklisted episodes are left out."""
    library = await make_library(tmp_path / "media")
    series, files = await library.series(
        "Invented Show", [(1, 1, None), (1, 2, None), (1, 3, None)]
    )
    await add_output(Path(files[(1, 1)].path))
    async with session_scope() as session:
        session.add(BlocklistEntry(video_path=files[(1, 3)].path, language=None, reason="test"))
    body = {"seriesIds": [series], "language": "fr"}
    every = (await client.post("/api/v1/estimate", json=body)).json()
    assert len(every["items"]) == 3
    open_only = (await client.post("/api/v1/estimate", json=body | {"onlyMissing": True})).json()
    assert [i["videoPath"] for i in open_only["items"]] == [files[(1, 2)].path]
    assert open_only["totalCostUsd"] == pytest.approx(open_only["items"][0]["estimate"]["costUsd"])


async def test_estimate_unknown_price_and_bad_input(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    library = await make_library(tmp_path / "media")
    movie, _ = await library.movie("Invented Film")
    await put_settings(
        "translation", models={"translation": {"provider": "anthropic", "model": "invented-model"}}
    )
    body = (await client.post("/api/v1/estimate", json={"movieIds": [movie]})).json()
    assert body["totalCostUsd"] is None and body["items"][0]["estimate"]["costUsd"] is None
    # Issue #10: a model on an OpenAI-compatible server in the local network costs nothing.
    await put_settings(
        "translation",
        openaiCompatible={"baseUrl": "http://192.168.1.20:11434/v1"},
        models={"translation": {"provider": "openai_compatible", "model": "invented-local"}},
    )
    body = (await client.post("/api/v1/estimate", json={"movieIds": [movie]})).json()
    assert body["totalCostUsd"] == 0 and body["items"][0]["estimate"]["costUsd"] == 0
    outside = await client.post("/api/v1/estimate", json={"videoPaths": [str(tmp_path / "x.mkv")]})
    assert (outside.status_code, outside.json()["code"]) == (403, "path_not_allowed")
    bad = await client.post("/api/v1/estimate", json={"language": "Klingonish"})
    assert (bad.status_code, bad.json()["code"]) == (422, "validation_error")
    for key in ("movieIds", "seriesIds", "episodeIds"):  # ids past BIGINT overflow the driver
        bad = await client.post("/api/v1/estimate", json={key: [2**70]})
        assert (bad.status_code, bad.json()["code"]) == (422, "validation_error"), key

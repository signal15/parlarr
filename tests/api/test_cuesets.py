"""Cue sets and cues over HTTP (read side; the cue editor's PUT is PR-19)."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core.models import CueFlag
from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import save_cue_set
from tests.pipeline.test_cuestore import PLAN, cue
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.fixture
async def sets(client: httpx2.AsyncClient, tmp_path: Path) -> tuple[Path, list[int]]:
    root = tmp_path / "media"
    root.mkdir()
    video = root / "Alpha.mkv"
    video.write_bytes(b"video")
    await put_settings("media_management", libraryRoots=[str(root)])
    cues = [
        cue(0),
        cue(1, flags=[CueFlag.LOW_CONFIDENCE.value]),
        cue(2, flags=[CueFlag.MUSIC.value]),
        cue(3, flags=[CueFlag.SOURCE_FIXED.value], original_text="Bonjur Inès"),
    ]
    ids = []
    async with session_scope() as session:
        ids.append(await save_cue_set(str(video), "fr", None, PLAN, cues[:1], session))
        ids.append(await save_cue_set(str(video), "fr", None, PLAN, cues, session))
        ids.append(await save_cue_set(str(video), "de", None, PLAN, cues[:2], session))
    return video, ids


async def test_cueset_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for path in ("/api/v1/cuesets", "/api/v1/cuesets/1", "/api/v1/cuesets/1/cues"):
            assert (await anon.get(path)).status_code == 401, path


async def test_list_and_get(client: httpx2.AsyncClient, sets: tuple[Path, list[int]]) -> None:
    video, (old, current, german) = sets
    everything = (await client.get("/api/v1/cuesets")).json()
    assert [s["id"] for s in everything] == [german, current, old]
    french = await client.get("/api/v1/cuesets", params={"videoPath": str(video), "language": "fr"})
    assert [(s["id"], s["isCurrent"]) for s in french.json()] == [(current, True), (old, False)]
    one = (await client.get(f"/api/v1/cuesets/{current}")).json()
    assert (one["cueCount"], one["flaggedCount"], one["sourceKind"]) == (4, 2, "sidecar")
    assert one["sourceDetail"]["primary"]["label"] == "Sidecar fr.srt"
    assert (await client.get("/api/v1/cuesets/999")).status_code == 404
    outside = await client.get("/api/v1/cuesets", params={"videoPath": "/etc/x.mkv"})
    assert outside.status_code == 403


async def test_cues_with_review_filter_and_pages(
    client: httpx2.AsyncClient, sets: tuple[Path, list[int]]
) -> None:
    _, (_, current, _) = sets
    page = (await client.get(f"/api/v1/cuesets/{current}/cues", params={"pageSize": 3})).json()
    assert (page["totalRecords"], page["pageSize"], len(page["records"])) == (4, 3, 3)
    assert page["records"][0]["cueSetId"] == current and page["records"][0]["edited"] is False
    assert page["records"][0]["lit"] == [["hello", 0], ["Inès", 1]]
    second = (
        await client.get(f"/api/v1/cuesets/{current}/cues", params={"pageSize": 3, "page": 2})
    ).json()
    assert [r["index"] for r in second["records"]] == [3]
    review = (
        await client.get(f"/api/v1/cuesets/{current}/cues", params={"filter": "review"})
    ).json()
    assert [r["index"] for r in review["records"]] == [1, 3]
    assert review["records"][1]["originalText"] == "Bonjur Inès"
    assert (await client.get("/api/v1/cuesets/999/cues")).status_code == 404
    bad = await client.get(f"/api/v1/cuesets/{current}/cues", params={"filter": "odd"})
    assert bad.status_code == 422
    assert review["pageSize"] == 50  # the default
    too_big = await client.get(f"/api/v1/cuesets/{current}/cues", params={"pageSize": 501})
    assert too_big.status_code == 422

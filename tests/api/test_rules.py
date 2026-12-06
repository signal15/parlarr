"""Auto-generate rule endpoints over HTTP (02-contracts.md section 13.1, PR-17)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.jobs import workers
from parlarr.jobs.payloads import JobType
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import job_count, wait_status
from tests.plugins.recommendations import make_library

pytestmark = pytest.mark.anyio

RULE: dict[str, Any] = {
    "name": "French films",
    "kinds": ["movie"],
    "languages": ["French"],
    "tags": ["learn"],
    "onImport": True,
    "scheduled": True,
    "episodeScope": "all",
    "maxItemsPerRun": 5,
}


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_rule_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in (
            ("GET", "/api/v1/rules"),
            ("POST", "/api/v1/rules"),
            ("GET", "/api/v1/rules/1"),
            ("PUT", "/api/v1/rules/1"),
            ("DELETE", "/api/v1/rules/1"),
            ("POST", "/api/v1/rules/1/run"),
            ("POST", "/api/v1/rules/preview"),
        ):
            response = await anon.request(
                method, path, json=RULE if method in ("POST", "PUT") else None
            )
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized"), path


async def test_crud(client: httpx2.AsyncClient) -> None:
    assert (await client.get("/api/v1/rules")).json() == []
    created = await client.post("/api/v1/rules", json=RULE)
    assert created.status_code == 200, created.text
    rule = created.json()
    assert rule["languages"] == ["fr"] and rule["enabled"] is True
    assert (rule["layout"], rule["maxCostUsdPerItem"], rule["lastRunAt"]) == (None, None, None)
    assert rule["connectionIds"] == [] and rule["qualityProfiles"] == []
    assert (await client.get(f"/api/v1/rules/{rule['id']}")).json() == rule
    changed = await client.put(
        f"/api/v1/rules/{rule['id']}",
        json=RULE
        | {"name": "Renamed", "enabled": False, "maxCostUsdPerItem": 1.5, "layout": "column"},
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["name"], changed.json()["enabled"], changed.json()["layout"]) == (
        "Renamed",
        False,
        "column",
    )
    assert [r["name"] for r in (await client.get("/api/v1/rules")).json()] == ["Renamed"]
    assert (await client.delete(f"/api/v1/rules/{rule['id']}")).status_code == 204
    for method in ("GET", "DELETE"):
        missing = await client.request(method, f"/api/v1/rules/{rule['id']}")
        assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    missing = await client.put("/api/v1/rules/999", json=RULE)
    assert missing.status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        {"kinds": []},
        {"kinds": ["episode"]},
        {"languages": ["Klingonish"]},
        {"onImport": False, "scheduled": False},
        {"maxItemsPerRun": 0},
        {"maxCostUsdPerItem": -1},
        {"name": "  "},
        {"episodeScope": "some"},
        {"layout": "sideways"},
        {"connectionIds": [0]},
        {"connectionIds": [2**70]},  # would overflow the database driver
    ],
)
async def test_validation(client: httpx2.AsyncClient, change: dict[str, Any]) -> None:
    response = await client.post("/api/v1/rules", json=RULE | change)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")
    preview = await client.post("/api/v1/rules/preview", json=RULE | change)
    assert (preview.status_code, preview.json()["code"]) == (422, "validation_error")


async def test_acceptance5_preview_lists_targets_without_enqueueing(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    library = await make_library(tmp_path / "media")
    await library.movie("Invented Tagged Film", tags=["learn"])
    await library.movie("Invented Other Film")
    await library.series("Invented Show", [(1, 1, None)], tags=["learn"])
    before = await job_count()
    response = await client.post("/api/v1/rules/preview", json=RULE)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["totalMatches"] == 1
    [match] = preview["matches"]
    assert (match["title"], match["titleKind"], match["language"]) == (
        "Invented Tagged Film (2021)",
        "movie",
        "fr",
    )
    assert preview["estimatedCostUsd"] > 0
    assert await job_count() == before  # nothing enqueued
    assert (await client.get("/api/v1/rules")).json() == []  # nothing saved
    series = (await client.post("/api/v1/rules/preview", json=RULE | {"kinds": ["series"]})).json()
    assert [m["title"] for m in series["matches"]] == ["Invented Show S01E01 · Invented episode 1"]
    new_only = RULE | {"kinds": ["series"], "episodeScope": "new_only"}
    assert (await client.post("/api/v1/rules/preview", json=new_only)).json()["totalMatches"] == 0


async def test_run_now_enqueues_an_auto_generate_job(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    library = await make_library(tmp_path / "media")
    await library.movie("Invented Tagged Film", tags=["learn"])
    rule = (await client.post("/api/v1/rules", json=RULE | {"enabled": False})).json()
    response = await client.post(f"/api/v1/rules/{rule['id']}/run")
    assert response.status_code == 200, response.text
    ref = response.json()
    assert ref["created"] is True
    job = await wait_status(ref["id"], "completed", "failed")
    assert job.status == "completed", job.error_message
    assert job.payload == {"trigger": "manual", "rule_id": rule["id"], "media_file_id": None}
    assert job.result and len(job.result["job_ids"]) == 1
    await workers.stop()
    async with session_scope() as session:
        generate = await session.scalar(sa.select(Job).where(Job.type == JobType.GENERATE))
    assert generate and (generate.requested_by, generate.priority) == ("rule", -10)
    assert (await client.get(f"/api/v1/rules/{rule['id']}")).json()["lastRunAt"] is not None
    missing = await client.post("/api/v1/rules/999/run")
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")


async def test_rule_run_skips_files_whose_outputs_cannot_be_written(
    client: httpx2.AsyncClient, tmp_path: Path
) -> None:
    """Issue #121: a rule does not queue a job that its output pre-flight would stop (a user
    file at the target); the run reports it in ``skipped`` instead, on every run."""
    library = await make_library(tmp_path / "media")
    _, media = await library.movie("Invented Tagged Film", tags=["learn"])
    assert media is not None
    video = Path(media.path).resolve()
    video.with_name(f"{video.stem}.fr.learn.ass").write_bytes(b"the user's own subtitle")
    rule = (await client.post("/api/v1/rules", json=RULE | {"enabled": False})).json()
    ref = (await client.post(f"/api/v1/rules/{rule['id']}/run")).json()
    job = await wait_status(ref["id"], "completed", "failed")
    assert job.status == "completed", job.error_message
    assert job.result and job.result["job_ids"] == []
    [skipped] = job.result["skipped"]
    assert skipped["video_path"] == media.path
    assert "was not written by Parlarr" in skipped["reason"]
    async with session_scope() as session:
        assert await session.scalar(sa.select(Job).where(Job.type == JobType.GENERATE)) is None

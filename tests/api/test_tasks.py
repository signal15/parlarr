"""System → Tasks endpoints over HTTP (02-contracts.md section 13, PR-09)."""

from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.jobs import registry
from parlarr.jobs.payloads import JobType
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import Gate, wait_status, wait_until

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_task_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in (
            ("GET", "/api/v1/system/tasks"),
            ("PUT", "/api/v1/system/tasks/cleanup"),
            ("POST", "/api/v1/system/tasks/cleanup/run"),
        ):
            response = await anon.request(method, path, json={} if method != "GET" else None)
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_cleanup_task_is_listed_and_budget_window_is_not(
    client: httpx2.AsyncClient,
) -> None:
    response = await client.get("/api/v1/system/tasks")
    assert response.status_code == 200
    tasks = response.json()
    # budget_window is not a task (A§2.3); backup, update_check: PR-15; library_sync: PR-12;
    # auto_generate, recommendations_refresh: PR-17; usage_ping: brief D22; model_check: #11.
    assert [t["name"] for t in tasks] == [
        "auto_generate",
        "backup",
        "cleanup",
        "library_sync",
        "model_check",
        "recommendations_refresh",
        "update_check",
        "usage_ping",
    ]
    cleanup = next(t for t in tasks if t["name"] == "cleanup")
    assert cleanup["jobType"] == "cleanup" and cleanup["intervalMinutes"] == 360
    assert cleanup["enabled"] and not cleanup["running"]
    assert cleanup["lastStartedAt"] is None and cleanup["nextRunAt"] is not None


async def task(client: httpx2.AsyncClient, name: str) -> dict[str, Any]:
    tasks = (await client.get("/api/v1/system/tasks")).json()
    return next(t for t in tasks if t["name"] == name)


async def test_update_task_validates_and_persists(client: httpx2.AsyncClient) -> None:
    updated = await client.put(
        "/api/v1/system/tasks/cleanup", json={"intervalMinutes": 30, "enabled": False}
    )
    assert updated.status_code == 200
    assert (updated.json()["intervalMinutes"], updated.json()["enabled"]) == (30, False)
    listed = await task(client, "cleanup")
    assert listed["intervalMinutes"] == 30 and not listed["enabled"]
    too_short = await client.put(
        "/api/v1/system/tasks/cleanup", json={"intervalMinutes": 4, "enabled": True}
    )
    assert (too_short.status_code, too_short.json()["code"]) == (422, "validation_error")
    unknown = await client.put(
        "/api/v1/system/tasks/nope", json={"intervalMinutes": 30, "enabled": True}
    )
    assert (unknown.status_code, unknown.json()["code"]) == (404, "not_found")


async def test_run_now_enqueues_and_reports_the_run(client: httpx2.AsyncClient) -> None:
    """Acceptance 8: "run now" enqueues immediately; the task shows running, then its last
    run."""
    gate = Gate()
    registry.register(JobType.CLEANUP, gate)  # replaces the real cleanup for this test
    response = await client.post("/api/v1/system/tasks/cleanup/run")
    assert response.status_code == 200
    ref = response.json()
    assert ref["created"] and ref["status"] == "queued"

    async def running() -> bool:
        return bool((await task(client, "cleanup"))["running"])

    await wait_until(running)
    again = (await client.post("/api/v1/system/tasks/cleanup/run")).json()
    assert (again["id"], again["created"]) == (ref["id"], False)  # never twice at once
    gate.release.set()
    await wait_status(ref["id"], "completed")

    async def finished() -> bool:
        return (await task(client, "cleanup"))["lastStatus"] == "completed"

    await wait_until(finished)
    cleanup = await task(client, "cleanup")
    assert not cleanup["running"] and cleanup["lastDurationMs"] >= 0
    missing = await client.post("/api/v1/system/tasks/nope/run")
    assert missing.status_code == 404

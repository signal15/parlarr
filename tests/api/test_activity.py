"""Activity endpoints over HTTP: queue, history, job detail and actions, bulk actions and the
blocklist (02-contracts.md section 13, PR-09)."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api.routes import activity
from parlarr.db.models.jobs import JobBatch, JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import payloads, queue, registry
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy, TaskPayload
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import Gate, make_job, wait_status, wait_until

pytestmark = pytest.mark.anyio

ROUTES = [
    ("GET", "/api/v1/queue"),
    ("GET", "/api/v1/history"),
    ("GET", "/api/v1/jobs/1"),
    ("POST", "/api/v1/jobs/1/cancel"),
    ("POST", "/api/v1/jobs/1/pause"),
    ("POST", "/api/v1/jobs/1/resume"),
    ("POST", "/api/v1/jobs/1/retry"),
    ("PUT", "/api/v1/jobs/1/priority"),
    ("DELETE", "/api/v1/jobs/1"),
    ("POST", "/api/v1/jobs/bulk"),
    ("GET", "/api/v1/blocklist"),
    ("POST", "/api/v1/blocklist"),
    ("DELETE", "/api/v1/blocklist/1"),
]


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    # The lifespan registers the pipeline handlers (PR-10); these jobs must stay queued.
    for job_type in (JobType.GENERATE, JobType.PROBE):
        registry._handlers.pop(job_type, None)
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def generate(n: int, priority: int = 0) -> int:
    payload = GeneratePayload(video_path=f"/media/movies/Invented Film {n}.mkv", language="fr")
    ref = await queue.enqueue_generate(
        payload, title=f"Invented Film {n}", requested_by=RequestedBy.UI, priority=priority
    )
    assert ref is not None
    return ref.id


async def test_activity_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in ROUTES:
            response = await anon.request(method, path, json={} if method != "GET" else None)
            assert response.status_code == 401, (method, path)
            assert response.json()["code"] == "unauthorized"


async def test_queue_lists_active_jobs_of_a_lane_in_claim_order(
    client: httpx2.AsyncClient,
) -> None:
    low, high, normal = await generate(1, -10), await generate(2, 10), await generate(3)
    probe = await queue.enqueue(
        JobType.PROBE,
        payloads.ProbePayload(video_path="/m/p.mkv"),
        title="p",
        requested_by=RequestedBy.SYSTEM,
    )
    await queue.cancel(normal)
    response = await client.get("/api/v1/queue")
    assert response.status_code == 200
    page = response.json()
    assert (page["page"], page["pageSize"], page["totalRecords"]) == (1, 50, 2)
    assert [r["id"] for r in page["records"]] == [high, low]
    first = page["records"][0]
    assert first["title"] == "Invented Film 2" and first["costUsd"] == 0.0
    assert set(first) >= {"etaSeconds", "pauseReason", "notBefore", "videoPath", "requestedBy"}
    probes = (await client.get("/api/v1/queue", params={"lane": "probe"})).json()
    assert [r["id"] for r in probes["records"]] == [probe.id]
    paused = await client.get("/api/v1/queue", params={"status": "cancelled"})
    assert [r["id"] for r in paused.json()["records"]] == [normal]


async def test_paging_and_sorting_follow_the_api_conventions(client: httpx2.AsyncClient) -> None:
    ids = [await generate(n) for n in range(5)]
    page2 = (await client.get("/api/v1/queue", params={"page": 2, "pageSize": 2})).json()
    assert page2["totalRecords"] == 5 and [r["id"] for r in page2["records"]] == ids[2:4]
    by_title = await client.get(
        "/api/v1/queue", params={"sortKey": "title", "sortDirection": "desc"}
    )
    assert [r["id"] for r in by_title.json()["records"]] == ids[::-1]
    bad = await client.get("/api/v1/queue", params={"sortKey": "password"})
    assert (bad.status_code, bad.json()["code"]) == (400, "bad_request")
    too_big = await client.get("/api/v1/queue", params={"pageSize": 501})
    assert (too_big.status_code, too_big.json()["code"]) == (422, "validation_error")


async def test_history_filters_by_status_type_path_and_since(
    client: httpx2.AsyncClient,
) -> None:
    one, two = await generate(1), await generate(2)
    await queue.cancel(one)
    await queue.cancel(two)
    other = await make_job("failed", finished_at=payloads.now())
    history = (await client.get("/api/v1/history")).json()
    assert [r["id"] for r in history["records"]] == [other.id, two, one]  # newest first
    failed = (await client.get("/api/v1/history", params={"status": "failed"})).json()
    assert [r["id"] for r in failed["records"]] == [other.id]
    by_type = (await client.get("/api/v1/history", params={"type": "generate"})).json()
    assert by_type["totalRecords"] == 2
    by_path = await client.get(
        "/api/v1/history", params={"videoPath": "/media/movies/Invented Film 1.mkv"}
    )
    assert [r["id"] for r in by_path.json()["records"]] == [one]
    future = await client.get("/api/v1/history", params={"since": "2999-01-01T00:00:00Z"})
    assert future.json()["totalRecords"] == 0


async def test_job_detail_has_payload_stages_batches_and_camelcase_result(
    client: httpx2.AsyncClient,
) -> None:
    job = await make_job(
        "completed",
        type="generate",
        lane="media",
        payload={"video_path": "/m/a.mkv", "language": "fr"},
        result={"source_kind": "embedded", "files": [{"output_path": "/m/a.fr.learn.ass"}]},
        warnings=[{"code": "w", "message": "m", "stage": "select"}],
        finished_at=payloads.now(),
    )
    async with session_scope() as session:
        session.add(
            JobStage(
                job_id=job.id,
                stage="select",
                position=1,
                status="completed",
                data={"chosen_source": "embedded"},
            )
        )
        session.add(JobStage(job_id=job.id, stage="probe", position=0, status="completed"))
        for index, status in enumerate(["completed", "completed", "failed"]):
            session.add(
                JobBatch(
                    job_id=job.id,
                    stage="translate",
                    batch_index=index,
                    status=status,
                    first_item=index * 4,
                    last_item=index * 4 + 3,
                )
            )
    response = await client.get(f"/api/v1/jobs/{job.id}")
    assert response.status_code == 200
    detail = response.json()
    assert detail["payload"]["videoPath"] == "/m/a.mkv" and detail["payload"]["regenerate"] is False
    assert [s["stage"] for s in detail["stages"]] == ["probe", "select"]
    assert detail["stages"][1]["data"] == {"chosenSource": "embedded"}
    assert detail["batches"] == {"translate": {"total": 3, "completed": 2, "failed": 1}}
    assert detail["result"] == {
        "sourceKind": "embedded",
        "files": [{"outputPath": "/m/a.fr.learn.ass"}],
    }
    assert detail["warnings"] == [{"code": "w", "message": "m", "stage": "select"}]
    missing = await client.get("/api/v1/jobs/999")
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")


async def test_cancel_pause_resume_priority_and_remove_over_http(
    client: httpx2.AsyncClient,
) -> None:
    job = await generate(1)
    paused = await client.post(f"/api/v1/jobs/{job}/pause")
    assert paused.json()["status"] == "paused" and paused.json()["pauseReason"] == "user"
    resumed = await client.post(f"/api/v1/jobs/{job}/resume", json={"overrideBudget": False})
    assert resumed.json()["status"] == "queued"
    priority = await client.put(f"/api/v1/jobs/{job}/priority", json={"priority": 42})
    assert priority.json()["priority"] == 42
    bad = await client.put(f"/api/v1/jobs/{job}/priority", json={"priority": 101})
    assert bad.status_code == 422
    early_remove = await client.delete(f"/api/v1/jobs/{job}")
    assert (early_remove.status_code, early_remove.json()["code"]) == (409, "conflict")
    cancelled = await client.post(f"/api/v1/jobs/{job}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    again = await client.post(f"/api/v1/jobs/{job}/cancel")
    assert (again.status_code, again.json()["code"]) == (409, "conflict")
    removed = await client.delete(f"/api/v1/jobs/{job}")
    assert removed.status_code == 204
    assert (await client.get(f"/api/v1/jobs/{job}")).status_code == 404


async def test_retry_over_http_resumes_or_starts_from_scratch(
    client: httpx2.AsyncClient,
) -> None:
    """R6 over HTTP: a failed job is retried; fromScratch also clears its stages."""
    runs: list[list[str]] = []

    async def handler(ctx: JobContext) -> None:
        stages = await ctx.stages()
        runs.append([s.status for s in stages])
        await ctx.init_stages(["probe"])
        await ctx.set_stage("probe", payloads.StageStatus.COMPLETED)
        if len(runs) == 1:
            raise RuntimeError("first run fails")

    registry.register(JobType.GENERATE, handler)
    job = await generate(1)
    await wait_status(job, "failed")
    retried = await client.post(f"/api/v1/jobs/{job}/retry")
    assert retried.status_code == 200 and retried.json()["attempt"] == 0
    await wait_status(job, "completed")
    assert runs[1] == ["completed"]  # resumed: the completed stage is still there
    await client.post(f"/api/v1/jobs/{job}/cancel")  # completed is final
    conflict = await client.post(f"/api/v1/jobs/{job}/retry", json={"fromScratch": True})
    assert conflict.status_code == 409


async def test_retry_from_scratch_over_http(client: httpx2.AsyncClient) -> None:
    job = await make_job("failed", snapshot={"a": 1}, finished_at=payloads.now())
    async with session_scope() as session:
        session.add(JobStage(job_id=job.id, stage="probe", position=0, status="completed"))
    response = await client.post(f"/api/v1/jobs/{job.id}/retry", json={"fromScratch": True})
    assert response.json()["status"] == "queued"
    detail = (await client.get(f"/api/v1/jobs/{job.id}")).json()
    assert detail["stages"] == [] and detail["progress"] == 0


async def test_cancel_a_running_job_over_http(client: httpx2.AsyncClient) -> None:
    gate = Gate()
    registry.register(JobType.CLEANUP, gate)
    ref = await queue.enqueue(
        JobType.CLEANUP, TaskPayload(), title="Cleanup", requested_by=RequestedBy.UI
    )

    async def started() -> bool:
        return bool(gate.started)

    await wait_until(started)
    response = await client.post(f"/api/v1/jobs/{ref.id}/cancel")
    assert response.json()["status"] == "running"  # acknowledged at the next checkpoint
    await wait_status(ref.id, "cancelled")


async def test_bulk_actions_report_each_id(client: httpx2.AsyncClient) -> None:
    one, two = await generate(1), await generate(2)
    result = await client.post(
        "/api/v1/jobs/bulk", json={"ids": [one, two, 999], "action": "cancel"}
    )
    assert result.status_code == 200
    body = result.json()
    assert body["succeeded"] == [one, two]
    assert body["failed"] == [{"id": 999, "code": "not_found", "message": "job 999 does not exist"}]
    blocked = await client.post(
        "/api/v1/jobs/bulk", json={"ids": [one, one, two], "action": "blocklist"}
    )
    assert blocked.json() == {"succeeded": [one, two], "failed": []}
    again = await client.post("/api/v1/jobs/bulk", json={"ids": [one], "action": "blocklist"})
    assert again.json()["succeeded"] == [one]  # already blocklisted counts as done
    entries = (await client.get("/api/v1/blocklist")).json()
    assert entries["totalRecords"] == 2 and entries["records"][0]["reason"] == "Added from Activity"
    retried = await client.post("/api/v1/jobs/bulk", json={"ids": [one], "action": "retry"})
    assert retried.json()["succeeded"] == [one]
    removed = await client.post("/api/v1/jobs/bulk", json={"ids": [one, two], "action": "remove"})
    assert removed.json()["succeeded"] == [two]
    assert removed.json()["failed"][0]["code"] == "conflict"  # one is queued again
    empty = await client.post("/api/v1/jobs/bulk", json={"ids": [], "action": "cancel"})
    assert empty.status_code == 422
    unknown = await client.post("/api/v1/jobs/bulk", json={"ids": [1], "action": "explode"})
    assert unknown.status_code == 422


async def test_blocklist_add_by_job_list_and_delete(client: httpx2.AsyncClient) -> None:
    job = await generate(1)
    created = await client.post("/api/v1/blocklist", json={"jobId": job, "reason": "Bad audio"})
    assert created.status_code == 201
    entry = created.json()
    assert entry["videoPath"] == "/media/movies/Invented Film 1.mkv" and entry["language"] == "fr"
    assert (entry["jobId"], entry["reason"]) == (job, "Bad audio")
    duplicate = await client.post("/api/v1/blocklist", json={"jobId": job})
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "conflict")
    listed = (await client.get("/api/v1/blocklist")).json()
    assert [r["id"] for r in listed["records"]] == [entry["id"]]
    assert (await client.delete(f"/api/v1/blocklist/{entry['id']}")).status_code == 204
    assert (await client.delete(f"/api/v1/blocklist/{entry['id']}")).status_code == 404
    neither = await client.post("/api/v1/blocklist", json={})
    assert (neither.status_code, neither.json()["code"]) == (400, "bad_request")


async def test_blocklist_path_must_be_inside_a_library_root(
    client: httpx2.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CQ-62: a path outside the library roots answers 403 path_not_allowed (until PR-10 adds
    media_management every path is outside, since there are no roots)."""
    root = tmp_path / "library"
    root.mkdir()
    video = root / "Invented Film.mkv"
    video.write_bytes(b"")
    outside = await client.post("/api/v1/blocklist", json={"videoPath": str(video)})
    assert (outside.status_code, outside.json()["code"]) == (403, "path_not_allowed")

    async def roots() -> list[str]:
        return [str(root)]

    monkeypatch.setattr(activity, "library_roots", roots)
    escape = await client.post("/api/v1/blocklist", json={"videoPath": f"{root}/../x.mkv"})
    assert (escape.status_code, escape.json()["code"]) == (403, "path_not_allowed")
    inside = await client.post("/api/v1/blocklist", json={"videoPath": str(video)})
    assert inside.status_code == 201
    assert inside.json()["language"] is None  # all languages
    assert await queue.is_blocklisted(str(video.resolve()), "de")

"""A stage row's error describes its latest attempt only (issue #14): before the fix a stage that
failed, was retried and then completed still carried the first attempt's error, and the job
drawer showed it in red under a Completed badge."""

from collections.abc import AsyncIterator

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.core.errors import ValidationFailed
from parlarr.db.models.jobs import JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import queue, registry
from parlarr.jobs.context import JobContext, WorkerContext
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy, StageStatus
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import make_job, wait_status

pytestmark = pytest.mark.anyio

ERROR = "cue 12 failed verification: empty translation"


async def handler(ctx: JobContext) -> None:
    """The verify stage fails on its first attempt (not retryable, so the job fails) and passes
    on the next one."""
    await ctx.init_stages(["verify", "render"])
    await ctx.set_stage("verify", StageStatus.RUNNING)
    stages = {s.stage: s for s in await ctx.stages()}
    if stages["verify"].attempt == 1:
        await ctx.set_stage("verify", StageStatus.FAILED, error=ERROR)
        raise ValidationFailed(ERROR)
    await ctx.set_stage("verify", StageStatus.COMPLETED)
    await ctx.set_stage("render", StageStatus.RUNNING)
    await ctx.set_stage("render", StageStatus.COMPLETED)


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    registry.register(JobType.GENERATE, handler)
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def stage_rows(client: httpx2.AsyncClient, job_id: int) -> dict[str, dict[str, object]]:
    response = await client.get(f"/api/v1/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return {s["stage"]: s for s in response.json()["stages"]}


async def test_retried_stage_that_completes_has_no_error(client: httpx2.AsyncClient) -> None:
    payload = GeneratePayload(video_path="/media/movies/Invented Film.mkv", language="fr")
    ref = await queue.enqueue_generate(payload, title="Invented Film", requested_by=RequestedBy.UI)
    assert ref is not None
    await wait_status(ref.id, "failed")
    verify = (await stage_rows(client, ref.id))["verify"]
    assert (verify["status"], verify["attempt"], verify["error"]) == ("failed", 1, ERROR)

    response = await client.post(f"/api/v1/jobs/{ref.id}/retry", json={})
    assert response.status_code == 200, response.text
    await wait_status(ref.id, "completed")
    verify = (await stage_rows(client, ref.id))["verify"]
    assert (verify["status"], verify["attempt"], verify["error"]) == ("completed", 2, None)


async def stored_error(job_id: int, stage: str) -> str | None:
    async with session_scope() as session:
        return await session.scalar(
            sa.select(JobStage.error).where(JobStage.job_id == job_id, JobStage.stage == stage)
        )


@pytest.mark.parametrize(
    "status",
    [StageStatus.RUNNING, StageStatus.COMPLETED, StageStatus.SKIPPED, StageStatus.PENDING],
)
async def test_every_status_but_failed_clears_the_error(job_db: None, status: StageStatus) -> None:
    ctx = WorkerContext(await make_job("running"))
    await ctx.init_stages(["verify"])
    await ctx.set_stage("verify", StageStatus.RUNNING)
    await ctx.set_stage("verify", StageStatus.FAILED, error=ERROR)
    assert await stored_error(ctx.job_id, "verify") == ERROR
    await ctx.set_stage("verify", status)
    assert await stored_error(ctx.job_id, "verify") is None

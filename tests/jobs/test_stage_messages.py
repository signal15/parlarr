"""Each stage keeps its own last progress message (issue #97 item 4): before the fix a stage
showed the message of the stage before it ("acquire: transcribing 100%"), because the stage
start flushed the previous message into the new stage's row, and a stage's last message was
lost when it finished between two throttled flushes."""

from collections.abc import AsyncIterator

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.jobs import queue, registry
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy, StageStatus
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import wait_status

pytestmark = pytest.mark.anyio

MESSAGES = {"probe": "reading the tracks", "transcribe": "transcribing 100%", "acquire": None}


async def handler(ctx: JobContext) -> None:
    """Three stages in quick succession (well inside the 2 s database flush interval); the
    last one reports progress without a message."""
    await ctx.init_stages(list(MESSAGES))
    for position, (stage, message) in enumerate(MESSAGES.items()):
        await ctx.set_stage(stage, StageStatus.RUNNING)
        ctx.progress(stage=stage, stage_progress=0.5, overall=position / 3, message="halfway")
        ctx.progress(
            stage=stage, stage_progress=1.0, overall=(position + 1) / 3, message=message or ""
        )
        await ctx.set_stage(stage, StageStatus.COMPLETED)


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    registry.register(JobType.GENERATE, handler)
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_each_stage_keeps_its_own_last_message(client: httpx2.AsyncClient) -> None:
    payload = GeneratePayload(video_path="/media/movies/Invented Film.mkv", language="fr")
    ref = await queue.enqueue_generate(payload, title="Invented Film", requested_by=RequestedBy.UI)
    assert ref is not None
    await wait_status(ref.id, "completed")
    response = await client.get(f"/api/v1/jobs/{ref.id}")
    assert response.status_code == 200, response.text
    stages = {s["stage"]: s["message"] for s in response.json()["stages"]}
    assert stages == MESSAGES


async def test_job_detail_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        assert (await anon.get("/api/v1/jobs/1")).status_code == 401

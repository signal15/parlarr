"""A generate job and a translation model the provider no longer offers (issue #11): the job
pauses with ``model_unavailable`` instead of failing, before any spend when the daily check
already knows, and resumes with the model chosen afterwards."""

from typing import Any

import pytest
import sqlalchemy as sa

from parlarr.db.models.jobs import JobStage
from parlarr.db.session import session_scope
from parlarr.jobs import maintenance
from parlarr.jobs.maintenance import model_check
from tests.plugins.jobs import StubContext, wait_status
from tests.plugins.llm import TEST_PRICES
from tests.plugins.pipeline import Pipeline

pytestmark = [pytest.mark.anyio, pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]

OLD, NEW = "claude-test-model", "claude-test-next"


def page(*ids: tuple[str, str]) -> dict[str, Any]:
    data = [
        {"type": "model", "id": i, "display_name": i, "created_at": "2026-01-01T00:00:00Z",
         "lifecycle": lifecycle, "line": "sonnet"}
        for i, lifecycle in ids
    ]  # fmt: skip
    return {"data": data, "has_more": False, "first_id": None, "last_id": None}


async def stages(job_id: int) -> dict[str, str]:
    async with session_scope() as session:
        rows = await session.scalars(sa.select(JobStage).where(JobStage.job_id == job_id))
        return {row.stage: row.status for row in rows}


async def test_known_missing_model_pauses_the_job_at_select_and_a_new_model_resumes_it(
    pipeline: Pipeline,
) -> None:
    pipeline.anthropic.fail(
        "GET /v1/models", status=200, body=page((OLD, "retired"), (NEW, "active")), times=None
    )
    await model_check.run(StubContext())  # type: ignore[arg-type]
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr", source="embedded")
    assert (job.status, job.pause_reason) == ("paused", "model_unavailable")
    assert job.error_message is not None and OLD in job.error_message
    rows = await stages(job.id)
    assert rows["probe"] == "completed"
    assert rows["select"] == "pending" and rows["translate"] == "pending"  # paused, not failed
    assert pipeline.anthropic.calls_to("POST", "/v1/messages") == []  # nothing was spent

    maintenance.register()
    price = TEST_PRICES[0] | {"model": NEW}  # priced, so no price_unknown pause follows
    await pipeline.configure(
        translation={
            "models": {"translation": {"provider": "anthropic", "model": NEW}},
            "price_table": [*TEST_PRICES, price],
        }
    )
    result = await model_check.run(StubContext())  # type: ignore[arg-type]
    assert (result.problems, result.resumed) == (0, 1)
    done = await wait_status(job.id, "completed", "failed", "paused", timeout=60)
    assert done.status == "completed", (done.pause_reason, done.error_code, done.error_message)
    assert set(pipeline.anthropic.models) == {NEW}  # the requeued job used the new model


async def test_model_not_found_during_translation_pauses_instead_of_failing(
    pipeline: Pipeline,
) -> None:
    maintenance.register()
    pipeline.anthropic.fail("POST /v1/messages", status=404, times=None)
    pipeline.anthropic.fail("GET /v1/models", status=200, body=page((NEW, "active")), times=None)
    media = pipeline.media()
    job = await pipeline.generate(media.video, language="fr", source="embedded")
    assert (job.status, job.pause_reason, job.error_code) == (
        "paused",
        "model_unavailable",
        "model_unavailable",
    )
    rows = await stages(job.id)
    assert rows["select"] == "completed" and rows["translate"] == "pending"
    assert len(pipeline.anthropic.calls_to("POST", "/v1/messages")) == 1  # no retries

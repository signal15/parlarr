"""Budget re-check (issue #97 item 3): when the ``budgets`` settings change, jobs paused by the
daily or monthly cap resume as soon as the estimate that paused them fits under the new caps,
instead of waiting for the day or month to end (01-architecture.md section 4.10)."""

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.core.events import EventType
from parlarr.jobs import costs, queue, registry, scheduler
from parlarr.jobs.context import BudgetPaused, JobContext
from parlarr.jobs.payloads import GeneratePayload, JobType, RequestedBy
from tests.jobs.test_costs import budget_job, entry
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import (
    Clock,
    EventLog,
    JobRunner,
    job_row,
    make_job,
    put_settings,
    wait_status,
)

pytestmark = pytest.mark.anyio


async def test_raising_the_daily_cap_resumes_the_paused_job_once_its_estimate_fits(
    job_runner: JobRunner, clock: Clock
) -> None:
    await put_settings("budgets", dailyLimitUsd=2.0, jobLimitUsd=None)
    await costs.service.record(entry(1_800_000))  # spent today by another job
    ref = await budget_job([500_000])
    job = await wait_status(ref.id, "paused")
    assert job.pause_reason == "budget_daily"
    # 1.80 spent + 0.50 needed > 2.20: still paused (the refused estimate is remembered).
    await put_settings("budgets", dailyLimitUsd=2.2)
    assert await scheduler.budget_recheck() == 0
    assert (await job_row(ref.id)).status == "paused"
    await put_settings("budgets", dailyLimitUsd=2.3)  # exactly at the cap is allowed
    assert await scheduler.budget_recheck() == 1
    job = await wait_status(ref.id, "completed")
    assert (job.pause_reason, job.not_before, job.cost_microusd) == (None, None, 500_000)


async def test_removing_the_monthly_cap_resumes_but_another_cap_still_holds(
    job_runner: JobRunner, clock: Clock
) -> None:
    await put_settings("budgets", monthlyLimitUsd=1.0, dailyLimitUsd=None, jobLimitUsd=None)
    first = await budget_job([1_200_000])
    assert (await wait_status(first.id, "paused")).pause_reason == "budget_monthly"
    await put_settings("budgets", monthlyLimitUsd=None, jobLimitUsd=1.0)  # the job cap now
    assert await scheduler.budget_recheck() == 0
    await put_settings("budgets", jobLimitUsd=None)
    assert await scheduler.budget_recheck() == 1
    await wait_status(first.id, "completed")


async def test_recheck_leaves_other_pauses_and_ended_windows_without_auto_resume(
    job_db: None, clock: Clock
) -> None:
    await put_settings("budgets", autoResume=False)
    later, earlier = clock.now + timedelta(hours=2), clock.now - timedelta(hours=1)
    today = await make_job("paused", pause_reason="budget_daily", not_before=later)
    ended = await make_job(
        "paused", pause_reason="budget_daily", not_before=earlier, active_key="d" * 64
    )
    others = [
        await make_job("paused", pause_reason=reason, active_key=reason[0] * 64)
        for reason in ("budget_job", "price_unknown", "user")
    ]
    assert await scheduler.budget_recheck() == 1
    assert (await job_row(today.id)).status == "queued"
    assert (await job_row(ended.id)).status == "paused"  # auto-resume is off: the user decides
    assert [(await job_row(j.id)).status for j in others] == ["paused"] * 3
    await put_settings("budgets", autoResume=True)
    assert await scheduler.budget_recheck() == 1
    assert (await job_row(ended.id)).status == "queued"


async def test_a_cap_raised_while_the_refused_job_unwinds_still_resumes_it(
    job_runner: JobRunner, event_log: type[EventLog]
) -> None:
    """Race: the cap refuses the estimate, the budgets are saved before the worker writes the
    pause (so ``budget_recheck`` finds no paused row), then the pause lands. The worker checks
    once more after the pause and requeues the job instead of leaving it waiting for the day."""
    await put_settings("budgets", dailyLimitUsd=1.0, jobLimitUsd=None)
    refusals: list[int] = []
    log = event_log(EventType.BUDGET_CAP_REACHED)

    async def handler(ctx: JobContext) -> None:
        try:
            await ctx.ensure_budget(1_500_000)
        except BudgetPaused:
            refusals.append(ctx.job_id)
            await put_settings("budgets", dailyLimitUsd=2.0)  # saved while the job unwinds
            assert await scheduler.budget_recheck() == 0  # still running: nothing to resume
            raise
        await ctx.record_usage(entry(1_500_000))

    registry.register(JobType.GENERATE, handler)
    payload = GeneratePayload(video_path="/media/movies/Invented Film.mkv", language="fr")
    ref = await queue.enqueue_generate(payload, title="Invented Film", requested_by=RequestedBy.UI)
    assert ref is not None
    job = await wait_status(ref.id, "completed")
    assert refusals == [ref.id]
    assert (job.pause_reason, job.not_before, job.cost_microusd) == (None, None, 1_500_000)
    # Requeued at once: no cap-reached notification for a cap that was already lifted.
    assert log.of(EventType.BUDGET_CAP_REACHED) == []


# --- at the API: saving the budgets settings runs the re-check ---


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_lesson10_a_raised_budget_resumes_a_paused_job(client: httpx2.AsyncClient) -> None:
    """Acceptance: raise ``dailyLimitUsd`` over HTTP; the paused job completes the same day."""
    budgets = (await client.get("/api/v1/settings/budgets")).json()
    body = budgets | {"dailyLimitUsd": 1.0, "jobLimitUsd": None}
    assert (await client.put("/api/v1/settings/budgets", json=body)).status_code == 200
    ref = await budget_job([1_500_000])
    assert (await wait_status(ref.id, "paused")).pause_reason == "budget_daily"
    raised = await client.put("/api/v1/settings/budgets", json=body | {"dailyLimitUsd": 2.0})
    assert raised.status_code == 200, raised.text
    job = await wait_status(ref.id, "completed")
    assert job.cost_microusd == 1_500_000


async def test_budget_settings_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        assert (await anon.put("/api/v1/settings/budgets", json={})).status_code == 401

"""Cost ledger and budgets: local-time windows, caps, unknown prices, auto-pause and auto-resume
(01-architecture.md section 4.10, PR-09 acceptance 6, spec lesson 10)."""

import asyncio
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from parlarr.core import events
from parlarr.db.models.jobs import UsageLedger
from parlarr.db.session import session_scope
from parlarr.jobs import costs, queue, registry, scheduler
from parlarr.jobs.context import BudgetPaused, JobContext, WorkerContext
from parlarr.jobs.costs import BudgetScope, UsageEntry
from parlarr.jobs.payloads import GeneratePayload, JobType, PauseReason, RequestedBy
from parlarr.translate.base import TokenUsage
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

USAGE = TokenUsage(input_tokens=1000, output_tokens=500, cached_input_tokens=200)


def entry(cost: int | None, job_id: int | None = None, model: str = "invented-model") -> UsageEntry:
    return UsageEntry(
        job_id=job_id,
        task="translation",
        provider="anthropic",
        model=model,
        usage=USAGE,
        cost_microusd=cost,
    )


async def test_money_converts_in_one_place() -> None:
    assert costs.to_microusd(10.0) == 10_000_000
    assert costs.to_microusd(0.0000015) == 2  # rounded to the nearest micro-USD
    assert costs.to_usd(2_500_000) == 2.5


async def test_windows_are_local_calendar_day_and_month(clock: Clock) -> None:
    clock.set_local(2026, 3, 29, 1, 30)  # Paris switches to summer time at 02:00 that day
    day_start, day_end = costs.day_window(clock.now)
    assert day_start == datetime(2026, 3, 28, 23, 0, tzinfo=UTC)  # 00:00 CET
    assert day_end == datetime(2026, 3, 29, 22, 0, tzinfo=UTC)  # next 00:00 is CEST: 23 h day
    month_start, month_end = costs.month_window(clock.now)
    assert month_start == datetime(2026, 2, 28, 23, 0, tzinfo=UTC)
    assert month_end == datetime(2026, 3, 31, 22, 0, tzinfo=UTC)
    clock.set_local(2026, 12, 31, 23, 59)
    assert costs.month_window(clock.now)[1] == datetime(2026, 12, 31, 23, 0, tzinfo=UTC)


async def test_record_writes_ledger_updates_job_totals_and_publishes(
    job_db: None, clock: Clock
) -> None:
    job = await make_job("running")
    log = EventLog(events.EventType.COST_UPDATED)
    assert await costs.service.record(entry(1_500_000, job.id)) == 1_500_000
    await costs.service.record(entry(None, job.id))  # unknown price: tokens still count
    stored = await job_row(job.id)
    assert stored.cost_microusd == 1_500_000
    assert (stored.input_tokens, stored.output_tokens, stored.cached_tokens) == (2000, 1000, 400)
    async with session_scope() as session:
        rows = list(await session.scalars(sa.select(UsageLedger).order_by(UsageLedger.id)))
    assert [r.cost_microusd for r in rows] == [1_500_000, None]
    assert rows[0].created_at == clock.now
    updates = log.of(events.EventType.COST_UPDATED)
    assert updates[-1] == {"jobId": job.id, "jobCostUsd": 1.5, "todayUsd": 1.5, "monthUsd": 1.5}
    log.close()


async def test_summary_sums_windows_models_and_unknown_prices(job_db: None, clock: Clock) -> None:
    clock.set_local(2026, 2, 27, 12, 0)  # last month
    await costs.service.record(entry(4_000_000))
    clock.set_local(2026, 3, 9, 12, 0)  # earlier this month
    await costs.service.record(entry(2_000_000, model="other-model"))
    clock.set_local(2026, 3, 10, 12, 0)  # today
    await costs.service.record(entry(1_000_000))
    await costs.service.record(entry(None))
    summary = await costs.service.summary()
    assert (summary.today_usd, summary.month_usd, summary.total_usd) == (1.0, 3.0, 7.0)
    assert (summary.job_limit_usd, summary.daily_limit_usd, summary.monthly_limit_usd) == (
        10.0,
        25.0,
        200.0,
    )
    assert summary.unknown_price_calls == 1
    assert summary.by_model == [
        {
            "provider": "anthropic",
            "model": "invented-model",
            "costUsd": 1.0,
            "inputTokens": 2000,
            "outputTokens": 1000,
        },
        {
            "provider": "anthropic",
            "model": "other-model",
            "costUsd": 2.0,
            "inputTokens": 1000,
            "outputTokens": 500,
        },
    ]


async def test_check_job_daily_and_monthly_caps(job_db: None, clock: Clock) -> None:
    await put_settings("budgets", jobLimitUsd=2.0, dailyLimitUsd=5.0, monthlyLimitUsd=8.0)
    job = await make_job("running")
    await costs.service.record(entry(1_500_000, job.id))
    allowed = await costs.service.check(job_id=job.id, estimate_microusd=500_000)
    assert allowed.allowed and allowed.spent_usd == 1.5  # exactly at the cap is allowed
    over_job = await costs.service.check(job_id=job.id, estimate_microusd=500_001)
    assert (over_job.allowed, over_job.scope, over_job.limit_usd) == (False, BudgetScope.JOB, 2.0)
    other = await make_job("running", active_key="o" * 64)
    clock.set_local(2026, 3, 1, 12, 0)
    await costs.service.record(entry(4_000_000))  # earlier this month
    clock.set_local(2026, 3, 10, 12, 0)
    await costs.service.record(entry(3_000_000))  # today: 4.5 USD with the job's 1.5
    daily = await costs.service.check(job_id=other.id, estimate_microusd=600_000)
    assert (daily.scope, daily.spent_usd, daily.estimate_usd) == (BudgetScope.DAILY, 4.5, 0.6)
    await put_settings("budgets", dailyLimitUsd=None)
    monthly = await costs.service.check(job_id=other.id, estimate_microusd=600_000)
    assert (monthly.scope, monthly.spent_usd) == (BudgetScope.MONTHLY, 8.5)
    await put_settings("budgets", monthlyLimitUsd=None, jobLimitUsd=None)
    assert (await costs.service.check(job_id=other.id, estimate_microusd=10**9)).allowed


async def test_budget_override_lifts_job_cap_and_unknown_price_only(job_db: None) -> None:
    await put_settings("budgets", jobLimitUsd=1.0, dailyLimitUsd=2.0)
    job = await make_job("running", budget_override=True)
    assert (await costs.service.check(job_id=job.id, estimate_microusd=1_500_000)).allowed
    assert (await costs.service.check(job_id=job.id, estimate_microusd=None)).allowed
    daily = await costs.service.check(job_id=job.id, estimate_microusd=2_500_000)
    assert daily.scope is BudgetScope.DAILY


async def budget_job(estimates: list[int | None]) -> queue.JobRef:
    """A generate job whose handler asks for each estimate in turn, records it and completes."""

    async def handler(ctx: JobContext) -> None:
        for estimate in estimates[len(ledger) :]:
            await ctx.checkpoint()
            await ctx.ensure_budget(estimate, model="invented-model")
            ledger.append(estimate)
            await ctx.record_usage(entry(estimate))

    ledger: list[int | None] = []
    registry.register(JobType.GENERATE, handler)
    payload = GeneratePayload(video_path="/media/movies/Invented Film.mkv", language="fr")
    ref = await queue.enqueue_generate(payload, title="Invented Film", requested_by=RequestedBy.UI)
    assert ref is not None
    return ref


async def test_lesson10_budget_cap_pauses_job(job_runner: JobRunner) -> None:
    """Spec lesson 10 (R7 bookkeeping): the batch that would exceed the per-job cap pauses the
    job with budget_job before the request; budget.cap_reached is published; resume with
    overrideBudget continues at that batch."""
    await put_settings("budgets", jobLimitUsd=1.0)
    log = EventLog(events.EventType.BUDGET_CAP_REACHED)
    ref = await budget_job([600_000, 600_000])
    job = await wait_status(ref.id, "paused")
    assert job.pause_reason == "budget_job" and job.cost_microusd == 600_000
    await log.wait(events.EventType.BUDGET_CAP_REACHED)
    cap = log.of(events.EventType.BUDGET_CAP_REACHED)[0]
    assert cap == {
        "scope": "job",
        "limitUsd": 1.0,
        "spentUsd": 0.6,
        "estimateUsd": 0.6,
        "jobId": ref.id,
        "jobTitle": "Invented Film",
        "model": None,  # only price_unknown names the model
    }
    await queue.resume(ref.id)  # without the override it pauses again at the same batch
    job = await wait_status(ref.id, "paused")
    assert job.cost_microusd == 600_000
    await queue.resume(ref.id, override_budget=True)
    job = await wait_status(ref.id, "completed")
    assert job.cost_microusd == 1_200_000 and job.budget_override
    log.close()


async def test_lesson10_unknown_price_pauses_when_configured(job_runner: JobRunner) -> None:
    """Spec lesson 10: an unknown price (estimate None) pauses with price_unknown when
    budgets.pause_on_unknown_price is on; otherwise the job runs and the ledger row has a NULL
    cost. Issue #10: the pause names the model, in the progress message and the event."""
    log = EventLog(events.EventType.BUDGET_CAP_REACHED)
    ref = await budget_job([None])
    job = await wait_status(ref.id, "paused")
    assert job.pause_reason == "price_unknown"
    assert job.progress_message == "No price for invented-model in the price table"
    await log.wait(events.EventType.BUDGET_CAP_REACHED)
    cap = log.of(events.EventType.BUDGET_CAP_REACHED)[0]
    assert (cap["scope"], cap["model"]) == ("price_unknown", "invented-model")
    await queue.cancel(ref.id)

    await put_settings("budgets", pauseOnUnknownPrice=False)
    ref = await budget_job([None])
    await wait_status(ref.id, "completed")
    async with session_scope() as session:
        rows = list(await session.scalars(sa.select(UsageLedger.cost_microusd)))
    assert rows == [None]
    log.close()


async def test_daily_cap_pauses_and_auto_resumes_after_the_day_rolls_over(
    job_runner: JobRunner, clock: Clock
) -> None:
    """Acceptance 6 (frozen clock)."""
    await put_settings("budgets", dailyLimitUsd=2.0, jobLimitUsd=None)
    clock.set_local(2026, 3, 10, 23, 0)
    await costs.service.record(entry(1_800_000))  # spent today by another job
    log = EventLog(events.EventType.BUDGET_CAP_REACHED)
    ref = await budget_job([500_000])
    job = await wait_status(ref.id, "paused")
    assert job.pause_reason == "budget_daily"
    assert job.not_before == datetime(2026, 3, 10, 23, 0, tzinfo=UTC)  # local midnight
    await log.wait(events.EventType.BUDGET_CAP_REACHED)
    assert log.of(events.EventType.BUDGET_CAP_REACHED)[0]["scope"] == "daily"
    assert await scheduler.budget_window() == 0  # same day: stays paused
    clock.set_local(2026, 3, 11, 0, 1)
    assert await scheduler.budget_window() == 1
    job = await wait_status(ref.id, "completed")
    assert job.pause_reason is None
    log.close()


async def test_budget_window_respects_auto_resume_and_reason(job_db: None, clock: Clock) -> None:
    past = clock.now.replace(hour=0)
    daily = await make_job("paused", pause_reason="budget_daily", not_before=past)
    monthly = await make_job(
        "paused", pause_reason="budget_monthly", not_before=past, active_key="m" * 64
    )
    job_cap = await make_job("paused", pause_reason="budget_job", active_key="j" * 64)
    user = await make_job("paused", pause_reason="user", active_key="u" * 64)
    await put_settings("budgets", autoResume=False)
    assert await scheduler.budget_window() == 0
    await put_settings("budgets", autoResume=True)
    assert await scheduler.budget_window() == 2
    assert (await job_row(daily.id)).status == "queued"
    assert (await job_row(monthly.id)).status == "queued"
    assert (await job_row(job_cap.id)).status == "paused"  # needs the user
    assert (await job_row(user.id)).status == "paused"


async def test_concurrent_jobs_cannot_share_the_same_headroom(job_db: None) -> None:
    """SEC-53: two jobs estimate 0.70 USD at the same moment under a 1.00 USD daily cap;
    exactly one may go ahead, the other pauses with budget_daily."""
    await put_settings("budgets", dailyLimitUsd=1.0, jobLimitUsd=None)
    contexts = [WorkerContext(await make_job("running", active_key=key * 64)) for key in ("a", "b")]
    outcomes = await asyncio.gather(
        *(ctx.ensure_budget(700_000) for ctx in contexts), return_exceptions=True
    )
    paused = [o for o in outcomes if isinstance(o, BudgetPaused)]
    assert outcomes.count(None) == 1 and len(paused) == 1
    assert paused[0].reason is PauseReason.BUDGET_DAILY
    winner = contexts[outcomes.index(None)]
    winner.close()  # the run ends: its reservation is released
    loser = contexts[1 - outcomes.index(None)]
    await loser.ensure_budget(700_000)


async def test_reservation_follows_the_remaining_estimate_and_recorded_spend(
    job_db: None,
) -> None:
    """A job's estimate is the remaining work of its stage, so concurrent batches of one job
    replace its reservation instead of adding to it; recorded spend reduces it."""
    await put_settings("budgets", dailyLimitUsd=1.0, jobLimitUsd=None)
    job = WorkerContext(await make_job("running", active_key="a" * 64))
    other = WorkerContext(await make_job("running", active_key="b" * 64))
    await asyncio.gather(job.ensure_budget(700_000), job.ensure_budget(700_000))
    with pytest.raises(BudgetPaused):
        await other.ensure_budget(400_000)  # 0.70 reserved + 0.40 > 1.00
    await job.record_usage(entry(300_000))  # 0.30 spent, 0.40 still reserved
    with pytest.raises(BudgetPaused):
        await other.ensure_budget(400_000)  # 0.30 + 0.40 + 0.40 > 1.00
    await other.ensure_budget(300_000)  # exactly at the cap
    # 0.30 spent + 0.30 reserved by the other job + 0.40: its own 0.40 is replaced, not added
    assert (await costs.service.check(job_id=job.job_id, estimate_microusd=400_000)).allowed
    job.close()
    other.close()
    assert (await costs.service.check(job_id=job.job_id, estimate_microusd=700_000)).allowed


async def test_spend_recorded_during_a_check_is_never_missed(
    job_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """record() commits its ledger row and then releases the reservation without the check lock.
    A check that has read the ledger windows must still count that spend: it snapshots the
    other reservations first, so the spend is counted twice at worst, never zero times."""
    await put_settings("budgets", dailyLimitUsd=1.0, jobLimitUsd=None)
    spender = await make_job("running", active_key="a" * 64)
    checker = await make_job("running", active_key="b" * 64)
    assert (
        await costs.service.check(job_id=spender.id, estimate_microusd=900_000, reserve=True)
    ).allowed
    windows_read, resume_check = asyncio.Event(), asyncio.Event()
    original = costs._windows

    async def held_windows(session: object) -> tuple[int, int]:
        result = await original(session)  # type: ignore[arg-type]
        if not windows_read.is_set():  # hold only the checker's read, not record()'s
            windows_read.set()
            await resume_check.wait()
        return result

    monkeypatch.setattr(costs, "_windows", held_windows)
    check = asyncio.create_task(costs.service.check(job_id=checker.id, estimate_microusd=200_000))
    await asyncio.wait_for(windows_read.wait(), 5)
    await costs.service.record(entry(500_000, spender.id))  # 0.50 spent, 0.40 still reserved
    resume_check.set()
    decision = await asyncio.wait_for(check, 5)
    # Truth: 0.50 spent + 0.40 reserved + 0.20 asked = 1.10 > 1.00.
    assert (decision.allowed, decision.scope) == (False, BudgetScope.DAILY)
    costs.service.release(spender.id)

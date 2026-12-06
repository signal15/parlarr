"""Cost ledger and budgets (01-architecture.md section 4.10, 02-contracts.md section 8.4).

Money is integer micro-USD everywhere in Python and the database; ``to_usd``/``to_microusd`` are
the only conversions to and from the API's and settings' USD floats. Daily and monthly windows
are local calendar days and months of the process's time zone (the container's ``TZ``).
"""

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import Job, UsageLedger
from parlarr.db.session import session_scope
from parlarr.jobs import payloads
from parlarr.settings.sections.budgets import BudgetsSettings
from parlarr.settings.service import get_service
from parlarr.translate.base import TokenUsage

MICRO = 1_000_000


def to_usd(microusd: int) -> float:
    return microusd / MICRO


def to_microusd(usd: float) -> int:
    return round(usd * MICRO)


def _local_midnight(day: date) -> datetime:
    """UTC instant of local midnight at the start of ``day`` (DST-aware: a naive datetime's
    ``astimezone`` reads it as local time)."""
    return datetime.combine(day, time()).astimezone(UTC)


def day_window(at: datetime) -> tuple[datetime, datetime]:
    """UTC start and end of the local calendar day containing ``at``."""
    day = at.astimezone().date()
    return _local_midnight(day), _local_midnight(day + timedelta(days=1))


def month_window(at: datetime) -> tuple[datetime, datetime]:
    """UTC start and end of the local calendar month containing ``at``."""
    first = at.astimezone().date().replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return _local_midnight(first), _local_midnight(following)


class BudgetScope(StrEnum):
    JOB = "job"
    DAILY = "daily"
    MONTHLY = "monthly"


class BudgetDecision(CamelModel):
    allowed: bool
    scope: BudgetScope | None  # the cap that would be exceeded; None + not allowed = no price
    limit_usd: float | None
    spent_usd: float
    estimate_usd: float | None


class UsageEntry(CamelModel):
    job_id: int | None
    task: Literal["translation", "fusion", "review", "transcription"]
    provider: str
    model: str
    usage: TokenUsage
    audio_ms: int = 0
    cost_microusd: int | None  # computed by the caller with translate.cost; None = unknown price


class CostSummary(CamelModel):
    today_usd: float
    month_usd: float
    total_usd: float
    daily_limit_usd: float | None
    monthly_limit_usd: float | None
    job_limit_usd: float | None
    # [{provider, model, costUsd, inputTokens, outputTokens}] this month
    by_model: list[dict[str, Any]]
    unknown_price_calls: int  # this month


async def _spent_since(session: AsyncSession, start: datetime | None) -> int:
    query = sa.select(sa.func.coalesce(sa.func.sum(UsageLedger.cost_microusd), 0))
    if start is not None:
        query = query.where(UsageLedger.created_at >= start)
    return int(await session.scalar(query) or 0)


async def _windows(session: AsyncSession) -> tuple[int, int]:
    """Micro-USD spent today and this month."""
    at = payloads.now()
    return (
        await _spent_since(session, day_window(at)[0]),
        await _spent_since(session, month_window(at)[0]),
    )


class CostService:
    """Budget checks and the ledger.

    Spend reaches the ledger only after an LLM call, so checks also count reservations: the
    latest allowed estimate of each running job (the estimate for the remaining work of its
    stage, 01-architecture.md section 4.10), reduced by every cost it records and released when
    its run ends. Checks run one at a time under a lock, so jobs that check at the same moment
    cannot all pass the same headroom.
    """

    # ponytail: an in-process lock and in-memory reservations; a CLI run in another process
    # is not counted until its spend reaches the ledger. Move reservations into the database if
    # concurrent CLI and server spend must share one cap exactly.

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._reserved: dict[int, int] = {}  # job id -> reserved micro-USD
        self._refused: dict[int, int] = {}  # job id -> the estimate a cap last refused

    async def check(
        self, *, job_id: int, estimate_microusd: int | None, reserve: bool = False
    ) -> BudgetDecision:
        """Would ``estimate_microusd`` more for this job exceed a cap? ``None`` = unknown price.

        The estimate replaces the job's own reservation; the other jobs' reservations count
        towards the daily and monthly caps. With ``reserve`` an allowed estimate becomes the
        job's reservation (``JobContext.ensure_budget``).

        ``budget_override`` (set by resuming with ``overrideBudget``) lifts the per-job cap and
        the unknown-price pause for that job; the daily and monthly caps always apply.
        """
        async with self._lock:
            decision = await self._decide(job_id, estimate_microusd)
            if reserve and decision.allowed:
                self._reserved[job_id] = estimate_microusd or 0
                self._refused.pop(job_id, None)
            elif reserve:
                self._refused[job_id] = estimate_microusd or 0
        return decision

    async def fits(self, job_id: int) -> bool:
        """Re-check of a budget-paused job (budget settings changed): would the estimate a cap
        refused it fit under every cap now, next to the running jobs' reservations?"""
        # ponytail: refused estimates live in memory; after a restart a paused job is re-checked
        # with 0 and, if its work still does not fit, pauses again at its next budget check.
        # Store the estimate on the job row if that extra pause ever matters.
        return (
            await self.check(job_id=job_id, estimate_microusd=self._refused.get(job_id, 0))
        ).allowed

    def reserved_microusd(self) -> int:
        """The running jobs' reservations, which count towards the daily and monthly caps."""
        return sum(self._reserved.values())

    def reserved_job_ids(self) -> frozenset[int]:
        """The jobs that hold a reservation."""
        return frozenset(self._reserved)

    def release(self, job_id: int, microusd: int | None = None) -> None:
        """Reduce the job's reservation by ``microusd`` spent, or drop it (``None``)."""
        left = 0 if microusd is None else self._reserved.get(job_id, 0) - microusd
        if left > 0:
            self._reserved[job_id] = left
        else:
            self._reserved.pop(job_id, None)

    async def _decide(self, job_id: int, estimate_microusd: int | None) -> BudgetDecision:
        budgets = get_service().get_cached(BudgetsSettings)
        # Snapshot the other reservations before reading the ledger: record() commits a row and
        # then releases the reservation, so a spend landing in between is counted twice (safe)
        # instead of in neither place.
        others = sum(amount for held, amount in self._reserved.items() if held != job_id)
        async with session_scope() as session:
            job = await session.get(Job, job_id)
            job_spent = job.cost_microusd if job else 0
            override = bool(job and job.budget_override)
            today, month = await _windows(session)
        today, month = today + others, month + others
        estimate = estimate_microusd or 0
        estimate_usd = None if estimate_microusd is None else to_usd(estimate_microusd)
        if estimate_microusd is None and budgets.pause_on_unknown_price and not override:
            return BudgetDecision(
                allowed=False,
                scope=None,
                limit_usd=None,
                spent_usd=to_usd(job_spent),
                estimate_usd=None,
            )
        caps = (
            (BudgetScope.JOB, None if override else budgets.job_limit_usd, job_spent),
            (BudgetScope.DAILY, budgets.daily_limit_usd, today),
            (BudgetScope.MONTHLY, budgets.monthly_limit_usd, month),
        )
        for scope, limit, spent in caps:
            if limit is not None and spent + estimate > to_microusd(limit):
                return BudgetDecision(
                    allowed=False,
                    scope=scope,
                    limit_usd=limit,
                    spent_usd=to_usd(spent),
                    estimate_usd=estimate_usd,
                )
        return BudgetDecision(
            allowed=True,
            scope=None,
            limit_usd=None,
            spent_usd=to_usd(job_spent),
            estimate_usd=estimate_usd,
        )

    async def record(self, entry: UsageEntry) -> int | None:
        """Write one ledger row, add it to the job's totals and publish ``cost.updated``."""
        usage = entry.usage
        job_cost: int | None = None
        async with session_scope() as session:
            session.add(
                UsageLedger(
                    job_id=entry.job_id,
                    task=entry.task,
                    provider=entry.provider,
                    model=entry.model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cached_input_tokens=usage.cached_input_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    audio_ms=entry.audio_ms,
                    cost_microusd=entry.cost_microusd,
                    created_at=payloads.now(),
                )
            )
            if entry.job_id is not None:
                job_cost = await session.scalar(
                    sa.update(Job)
                    .where(Job.id == entry.job_id)
                    .values(
                        cost_microusd=Job.cost_microusd + (entry.cost_microusd or 0),
                        input_tokens=Job.input_tokens + usage.input_tokens,
                        output_tokens=Job.output_tokens + usage.output_tokens,
                        cached_tokens=Job.cached_tokens + usage.cached_input_tokens,
                    )
                    .returning(Job.cost_microusd)
                )
            today, month = await _windows(session)
        if entry.job_id is not None:  # after the commit: the spend is in the ledger now
            self.release(entry.job_id, entry.cost_microusd or 0)
        events.bus.publish(
            events.EventType.COST_UPDATED,
            events.CostUpdated(
                job_id=entry.job_id,
                job_cost_usd=None if job_cost is None else to_usd(job_cost),
                today_usd=to_usd(today),
                month_usd=to_usd(month),
            ),
        )
        return entry.cost_microusd

    async def summary(self) -> CostSummary:
        budgets = get_service().get_cached(BudgetsSettings)
        month_start = month_window(payloads.now())[0]
        async with session_scope() as session:
            today, month = await _windows(session)
            total = await _spent_since(session, None)
            rows = await session.execute(
                sa.select(
                    UsageLedger.provider,
                    UsageLedger.model,
                    sa.func.coalesce(sa.func.sum(UsageLedger.cost_microusd), 0),
                    sa.func.sum(UsageLedger.input_tokens),
                    sa.func.sum(UsageLedger.output_tokens),
                    sa.func.count(UsageLedger.id) - sa.func.count(UsageLedger.cost_microusd),
                )
                .where(UsageLedger.created_at >= month_start)
                .group_by(UsageLedger.provider, UsageLedger.model)
                .order_by(UsageLedger.provider, UsageLedger.model)
            )
            groups = rows.all()
        return CostSummary(
            today_usd=to_usd(today),
            month_usd=to_usd(month),
            total_usd=to_usd(total),
            daily_limit_usd=budgets.daily_limit_usd,
            monthly_limit_usd=budgets.monthly_limit_usd,
            job_limit_usd=budgets.job_limit_usd,
            by_model=[
                {
                    "provider": provider,
                    "model": model,
                    "costUsd": to_usd(int(cost or 0)),
                    "inputTokens": int(input_tokens or 0),
                    "outputTokens": int(output_tokens or 0),
                }
                for provider, model, cost, input_tokens, output_tokens, _ in groups
            ],
            unknown_price_calls=sum(int(g[5] or 0) for g in groups),
        )


service = CostService()

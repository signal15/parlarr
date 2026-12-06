"""Costs: spending summary against the budgets, and the usage ledger (02-contracts.md
section 13, owner PR-09)."""

from datetime import datetime
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Query

from parlarr.api.models import ERROR_RESPONSES, Page
from parlarr.api.routes.activity import PagingDep, paged
from parlarr.core.models import CamelModel
from parlarr.db.models.jobs import UsageLedger
from parlarr.jobs import costs
from parlarr.jobs.costs import CostSummary

router = APIRouter(prefix="/costs", tags=["costs"], responses=ERROR_RESPONSES)


class LedgerEntry(CamelModel):
    id: int
    job_id: int | None
    task: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    cache_write_tokens: int
    audio_ms: int
    cost_usd: float | None  # None = price unknown
    created_at: datetime


@router.get("/summary", response_model=CostSummary)
async def get_cost_summary() -> CostSummary:
    """Spent today, this month and in total, the limits, and this month's spend per model."""
    return await costs.service.summary()


@router.get("/ledger", response_model=Page[LedgerEntry])
async def get_cost_ledger(
    paging: PagingDep,
    since: datetime | None = None,
    until: datetime | None = None,
    job_id: Annotated[int | None, Query(alias="jobId")] = None,
) -> Page[LedgerEntry]:
    """One row per billed provider call, newest first."""
    query = sa.select(UsageLedger)
    if since is not None:
        query = query.where(UsageLedger.created_at >= since)
    if until is not None:
        query = query.where(UsageLedger.created_at < until)
    if job_id is not None:
        query = query.where(UsageLedger.job_id == job_id)
    sort_keys: dict[str, Any] = {
        "id": UsageLedger.id,
        "createdAt": UsageLedger.created_at,
        "costUsd": UsageLedger.cost_microusd,
        "model": UsageLedger.model,
        "task": UsageLedger.task,
    }
    total, rows = await paged(
        query, paging, sort_keys, [UsageLedger.id.desc()], UsageLedger.id.desc()
    )
    return Page[LedgerEntry](
        page=paging.page,
        page_size=paging.page_size,
        total_records=total,
        records=[
            LedgerEntry(
                id=r.id,
                job_id=r.job_id,
                task=r.task,
                provider=r.provider,
                model=r.model,
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
                cached_input_tokens=r.cached_input_tokens,
                cache_write_tokens=r.cache_write_tokens,
                audio_ms=r.audio_ms,
                cost_usd=None if r.cost_microusd is None else costs.to_usd(r.cost_microusd),
                created_at=r.created_at,
            )
            for r in rows
        ],
    )

"""Cost endpoints over HTTP: summary and ledger (02-contracts.md section 13, PR-09)."""

from collections.abc import AsyncIterator

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.jobs import costs
from parlarr.jobs.costs import UsageEntry
from parlarr.translate.base import TokenUsage
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import Clock, make_job

pytestmark = pytest.mark.anyio


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def record(cost: int | None, job_id: int | None = None) -> None:
    usage = TokenUsage(input_tokens=1200, output_tokens=300, cache_write_tokens=50)
    await costs.service.record(
        UsageEntry(
            job_id=job_id,
            task="translation",
            provider="anthropic",
            model="invented-sonnet",
            usage=usage,
            cost_microusd=cost,
        )
    )


async def test_cost_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for path in ("/api/v1/costs/summary", "/api/v1/costs/ledger"):
            response = await anon.get(path)
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_summary_over_http(client: httpx2.AsyncClient) -> None:
    await record(2_500_000)
    await record(None)
    response = await client.get("/api/v1/costs/summary")
    assert response.status_code == 200
    body = response.json()
    assert (body["todayUsd"], body["monthUsd"], body["totalUsd"]) == (2.5, 2.5, 2.5)
    assert (body["jobLimitUsd"], body["dailyLimitUsd"], body["monthlyLimitUsd"]) == (
        10.0,
        25.0,
        200.0,
    )
    assert body["unknownPriceCalls"] == 1
    assert body["byModel"] == [
        {
            "provider": "anthropic",
            "model": "invented-sonnet",
            "costUsd": 2.5,
            "inputTokens": 2400,
            "outputTokens": 600,
        }
    ]


async def test_ledger_pages_and_filters(client: httpx2.AsyncClient, clock: Clock) -> None:
    job = await make_job("running")
    await record(1_000_000, job.id)
    clock.advance(3600)
    await record(None)
    clock.advance(3600)
    await record(250_000, job.id)
    page = (await client.get("/api/v1/costs/ledger", params={"pageSize": 2})).json()
    assert page["totalRecords"] == 3
    assert [r["costUsd"] for r in page["records"]] == [0.25, None]  # newest first
    first = page["records"][0]
    assert (first["jobId"], first["task"], first["provider"], first["model"]) == (
        job.id,
        "translation",
        "anthropic",
        "invented-sonnet",
    )
    assert (first["inputTokens"], first["cacheWriteTokens"], first["audioMs"]) == (1200, 50, 0)
    by_job = (await client.get("/api/v1/costs/ledger", params={"jobId": job.id})).json()
    assert by_job["totalRecords"] == 2
    window = await client.get(
        "/api/v1/costs/ledger",
        params={"since": "2026-03-10T12:30:00Z", "until": "2026-03-10T13:30:00Z"},
    )
    assert [r["costUsd"] for r in window.json()["records"]] == [None]
    by_cost = await client.get(
        "/api/v1/costs/ledger", params={"sortKey": "costUsd", "sortDirection": "desc"}
    )
    assert [r["costUsd"] for r in by_cost.json()["records"]][:2] == [1.0, 0.25]

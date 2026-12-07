"""Issue #171: the review-model requests that translate_batch and fuse_batch make after failed
repairs are billed as their own ledger rows (task ``review``, the review model, its price), in
the stages and in a whole job seen through the cost endpoints."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.jobs import costs
from parlarr.jobs.costs import BudgetScope
from parlarr.pipeline.stages import fuse as fuse_stage
from parlarr.pipeline.stages.fuse import FuseStage
from parlarr.pipeline.stages.translate import TranslateStage
from parlarr.settings.sections.translation import ModelRef, TranslationSettings
from parlarr.translate.base import TokenUsage
from parlarr.translate.batch import LlmTranslator
from parlarr.translate.cost import cost_microusd, find_price
from parlarr.translate.fusion import LlmFuser
from tests.mocks.llm_responder import LlmMockServer
from tests.pipeline.test_fuse import hybrid_context
from tests.pipeline.test_stages import context, prepared, snapshot
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings, wait_status
from tests.plugins.llm import TEST_PRICES
from tests.plugins.pipeline import configure
from tests.plugins.synth import SynthFactory
from tests.translate.helpers import (
    CLAUDE,
    REVIEW,
    REVIEW_USAGE,
    TASK_USAGE,
    InvalidUntilReview,
)

pytestmark = pytest.mark.anyio

MODELS = {"translation": CLAUDE.model_dump(), "review": REVIEW.model_dump()}


def cost(usage: TokenUsage, ref: ModelRef) -> int:
    price = find_price(TranslationSettings.model_validate({"price_table": TEST_PRICES}), ref)
    assert price is not None
    return cost_microusd(usage, price)


async def test_translate_stage_bills_the_review_fallback_under_the_review_model(
    tmp_path: Path,
) -> None:
    snap = snapshot(
        translation={"batch_size": 5, "repair_attempts": 0, "price_table": TEST_PRICES,
                     "models": MODELS},
    )  # fmt: skip
    ctx, job = context(tmp_path, snap=snap)
    ctx.work.write_json("prepared.json", prepared(3))
    provider = InvalidUntilReview()
    ctx._translator = LlmTranslator(snap.translation, {"anthropic": provider})
    assert await TranslateStage().run(ctx) == {"batches": 1, "cues": 3, "missing": []}
    assert provider.models == [CLAUDE.model, REVIEW.model]
    rows = [(u.task, u.provider, u.model, u.usage, u.cost_microusd) for u in job.usage]
    assert rows == [
        ("translation", "anthropic", CLAUDE.model, TASK_USAGE, cost(TASK_USAGE, CLAUDE)),
        ("review", "anthropic", REVIEW.model, REVIEW_USAGE, cost(REVIEW_USAGE, REVIEW)),
    ]
    assert cost(REVIEW_USAGE, REVIEW) != cost(REVIEW_USAGE, CLAUDE)  # the review price is used
    # The batch row's cost is split the same way: each model's tokens at its own price.
    assert job.batch_costs == {
        ("translate", 0): cost(TASK_USAGE, CLAUDE) + cost(REVIEW_USAGE, REVIEW)
    }


@pytest.mark.parametrize("priced", [True, False])
async def test_unknown_review_price_keeps_the_row_and_the_known_cost(
    tmp_path: Path, priced: bool
) -> None:
    """An unknown price is a row with no cost (counted in unknownPriceCalls); the batch row
    keeps the known cost, and has none when no model has a price."""
    prices = [p for p in TEST_PRICES if priced and p["model"] != REVIEW.model]
    snap = snapshot(
        translation={"batch_size": 5, "repair_attempts": 0, "price_table": prices,
                     "models": MODELS},
    )  # fmt: skip
    ctx, job = context(tmp_path, snap=snap)
    ctx.work.write_json("prepared.json", prepared(2))
    ctx._translator = LlmTranslator(snap.translation, {"anthropic": InvalidUntilReview()})
    await TranslateStage().run(ctx)
    known = cost(TASK_USAGE, CLAUDE) if priced else None
    assert [(u.task, u.cost_microusd) for u in job.usage] == [("translation", known),
                                                              ("review", None)]  # fmt: skip
    assert job.batch_costs == {("translate", 0): known}


async def test_fuse_stage_bills_the_review_fallback_under_the_review_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, job = hybrid_context(tmp_path)
    ctx.snapshot = ctx.snapshot.model_copy(
        update={
            "translation": TranslationSettings.model_validate(
                {"repair_attempts": 1, "price_table": TEST_PRICES, "models": MODELS}
            )
        }
    )
    provider = InvalidUntilReview()
    monkeypatch.setattr(
        fuse_stage, "LlmFuser", lambda settings: LlmFuser(settings, {"anthropic": provider})
    )
    await FuseStage().run(ctx)
    assert provider.models == [CLAUDE.model, CLAUDE.model, REVIEW.model]
    task_usage = TASK_USAGE + TASK_USAGE
    rows = [(u.task, u.model, u.usage, u.cost_microusd) for u in job.usage]
    assert rows == [
        ("fusion", CLAUDE.model, task_usage, cost(task_usage, CLAUDE)),
        ("review", REVIEW.model, REVIEW_USAGE, cost(REVIEW_USAGE, REVIEW)),
    ]
    assert job.batch_costs == {("fuse", 0): cost(task_usage, CLAUDE) + cost(REVIEW_USAGE, REVIEW)}


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
async def test_lesson10_review_fallback_counts_in_the_ledger_caps_and_summary(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    anthropic_mock: LlmMockServer,
    whisper_url: str,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
) -> None:
    """A generate job whose translation model gets cue 3 wrong with no repairs left: the review
    model's request is a ledger row at the review price, the per-job, daily and monthly caps
    count it, and /costs/summary lists the review model with its cost (lesson 10: enforce
    budgets)."""
    translation_settings.repair_attempts = 0
    translation_settings.models.review = REVIEW
    anthropic_mock.bad_lit = {3}
    await configure([str(tmp_path)], translation_settings, whisper_url)
    media = synth_media_factory()
    generated = await client.post(
        "/api/v1/generate", json={"videoPaths": [str(media.video)], "language": "fr"}
    )
    job = await wait_status(generated.json()["jobs"][0]["id"], "completed", "failed", timeout=60)
    assert job.status == "completed", (job.error_code, job.error_message)
    assert anthropic_mock.models.count(REVIEW.model) == 1

    ledger = await client.get("/api/v1/costs/ledger", params={"jobId": job.id, "pageSize": 100})
    records = ledger.json()["records"]
    (review,) = [r for r in records if r["task"] == "review"]
    assert (review["provider"], review["model"]) == ("anthropic", REVIEW.model)
    tokens = TokenUsage(
        input_tokens=review["inputTokens"],
        output_tokens=review["outputTokens"],
        cached_input_tokens=review["cachedInputTokens"],
        cache_write_tokens=review["cacheWriteTokens"],
    )
    assert review["costUsd"] == costs.to_usd(cost(tokens, REVIEW))
    assert {r["model"] for r in records if r["task"] in ("translation", "fusion")} == {CLAUDE.model}

    spent = sum(costs.to_microusd(r["costUsd"]) for r in records)
    assert job.cost_microusd == spent  # the job's spend, which the per-job cap reads
    # A cap the job's spend without the review row would fit under is exceeded.
    without_review = costs.to_usd(spent - cost(tokens, REVIEW))
    no_caps = {"jobLimitUsd": None, "dailyLimitUsd": None, "monthlyLimitUsd": None}
    for field, scope in (
        ("jobLimitUsd", BudgetScope.JOB),
        ("dailyLimitUsd", BudgetScope.DAILY),
        ("monthlyLimitUsd", BudgetScope.MONTHLY),
    ):
        await put_settings("budgets", **(no_caps | {field: without_review}))
        decision = await costs.service.check(job_id=job.id, estimate_microusd=0)
        assert (decision.allowed, decision.scope) == (False, scope)
        assert decision.spent_usd == costs.to_usd(spent)
    summary = (await client.get("/api/v1/costs/summary")).json()
    assert summary["todayUsd"] == summary["monthUsd"] == costs.to_usd(spent)
    by_model = {(m["provider"], m["model"]): m for m in summary["byModel"]}
    assert by_model["anthropic", REVIEW.model]["costUsd"] == review["costUsd"]
    assert by_model["anthropic", REVIEW.model]["inputTokens"] == review["inputTokens"]

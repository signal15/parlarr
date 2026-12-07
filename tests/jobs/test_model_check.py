"""Task ``model_check`` (issue #11) against the served LLM mocks: the warning and the one
notification for a missing or deprecated model, the replacement it names, clearing the warning,
requeueing the paused jobs with the live translation settings, the pause on a model the provider
no longer offers, and the run after a save of the translation settings. No network."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.api.routes import health
from parlarr.db.models.jobs import Job, JobBatch
from parlarr.db.session import session_scope
from parlarr.integrations import subscribers
from parlarr.integrations.notifications import Notification, NotificationEvent
from parlarr.jobs import maintenance, queue, registry
from parlarr.jobs.context import JobContext
from parlarr.jobs.maintenance import model_check
from parlarr.jobs.payloads import (
    TERMINAL,
    JobStatus,
    JobType,
    PauseReason,
    ProbePayload,
    RequestedBy,
)
from parlarr.settings.sections.translation import ProviderName, TranslationSettings
from parlarr.settings.service import get_service
from parlarr.translate.base import ModelInfo, ModelUnavailable
from tests.mocks.llm_responder import LlmMockServer
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import JobRunner, StubContext, job_row, make_job, wait_status
from tests.plugins.jobs import wait_until as wait_for
from tests.plugins.llm import ANTHROPIC_KEY, OPENAI_KEY

pytestmark = pytest.mark.anyio

MODEL = "claude-test-model"  # the translation model of the translation_settings fixture


def page(*models: dict[str, Any]) -> dict[str, Any]:
    data = [
        {"type": "model", "display_name": m["id"], "created_at": "2026-01-01T00:00:00Z"} | m
        for m in models
    ]
    return {"data": data, "has_more": False, "first_id": None, "last_id": None}


RETIRED = page(
    {"id": MODEL, "lifecycle": "retired", "line": "sonnet", "created_at": "2025-01-01T00:00:00Z"},
    {"id": "claude-next-1", "lifecycle": "active", "line": "sonnet",
     "created_at": "2026-03-01T00:00:00Z"},
    {"id": "claude-next-2", "lifecycle": "active", "line": "sonnet",
     "created_at": "2026-09-01T00:00:00Z"},
    {"id": "claude-small-9", "lifecycle": "active", "line": "haiku",
     "created_at": "2026-11-01T00:00:00Z"},
)  # fmt: skip


async def save(settings: TranslationSettings, **values: Any) -> None:
    """Store ``settings`` with ``values`` and the real keys (a JSON dump masks them)."""
    data = settings.model_dump(mode="json", by_alias=False) | values
    data["anthropic"]["api_key"] = ANTHROPIC_KEY
    data["openai_compatible"]["api_key"] = OPENAI_KEY
    await get_service().put("translation", data)


@pytest.fixture
async def configured(
    job_db: None, translation_settings: TranslationSettings
) -> TranslationSettings:
    await save(translation_settings)
    return translation_settings


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Notification]:
    notifications: list[Notification] = []

    async def notify(notification: Notification) -> None:
        notifications.append(notification)

    monkeypatch.setattr(subscribers, "notify", notify)
    return notifications


async def check() -> model_check.ModelCheckResult:
    return await model_check.run(StubContext())  # type: ignore[arg-type]


async def model_checks() -> list[Job]:
    async with session_scope() as session:
        return list(await session.scalars(sa.select(Job).where(Job.type == "model_check")))


async def model_check_finished() -> bool:
    # The check stores its warning, then notifies, and the worker finishes the job last: wait
    # for the job, not for the warning (issue #31).
    checks = await model_checks()
    return bool(checks) and all(c.status in TERMINAL for c in checks)


async def test_retired_model_raises_a_warning_naming_the_newest_of_its_line_and_notifies_once(
    configured: TranslationSettings, anthropic_mock: LlmMockServer, sent: list[Notification]
) -> None:
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED, times=None)
    result = await check()
    assert (result.problems, result.resumed) == (1, 0)
    warnings = await health.models_check()
    assert [(w.source, w.type) for w in warnings] == [("models", "warning")]
    assert warnings[0].message == (
        f"Translation model {MODEL} is no longer offered by Anthropic; choose another in "
        "Settings → Translation (the newest model of its line is claude-next-2)"
    )
    assert [(n.event, n.title) for n in sent] == [
        (NotificationEvent.MODEL_RETIREMENT, f"Translation model no longer offered: {MODEL}")
    ]
    await check()  # the next day: still missing, no second notification
    assert len(sent) == 1 and len(await health.models_check()) == 1


async def test_deprecated_model_warns_with_its_retirement_date(
    configured: TranslationSettings, anthropic_mock: LlmMockServer, sent: list[Notification]
) -> None:
    body = page(
        {"id": MODEL, "lifecycle": "deprecated", "line": "sonnet",
         "retires_at": "2027-02-01T00:00:00Z"},
        {"id": "claude-next-2", "lifecycle": "active", "line": "sonnet"},
    )  # fmt: skip
    anthropic_mock.fail("GET /v1/models", status=200, body=body)
    await check()
    [warning] = await health.models_check()
    assert warning.message == (
        f"Translation model {MODEL} is deprecated and retires on 2027-02-01; choose another in "
        "Settings → Translation (the newest model of its line is claude-next-2)"
    )
    assert sent[0].title == f"Translation model deprecated: {MODEL}"


async def test_every_configured_model_is_checked_and_openai_lists_name_no_replacement(
    configured: TranslationSettings,
    anthropic_mock: LlmMockServer,
    openai_mock: LlmMockServer,
    sent: list[Notification],
) -> None:
    models = {
        "translation": {"provider": "anthropic", "model": MODEL},
        "fusion": {"provider": "openai_compatible", "model": "gone-fusion-7b"},
        "review": {"provider": "anthropic", "model": "claude-gone-review"},
    }
    await save(configured, models=models)
    openai_mock.fail("GET /v1/models", status=200, body={"data": [{"id": "other-7b"}]})
    await check()
    messages = [w.message for w in await health.models_check()]
    assert messages == [
        "Hybrid fusion model gone-fusion-7b is no longer offered by the OpenAI-compatible "
        "server; choose another in Settings → Translation",
        "Review model claude-gone-review is no longer offered by Anthropic; choose another in "
        "Settings → Translation",
    ]
    assert len(sent) == 2
    assert len(anthropic_mock.calls_to("GET", "/v1/models")) == 1  # one list per provider


async def test_a_list_that_cannot_be_fetched_is_never_a_missing_model(
    configured: TranslationSettings, anthropic_mock: LlmMockServer, sent: list[Notification]
) -> None:
    anthropic_mock.fail("GET /v1/models", status=503, times=None)
    assert (await check()).problems == 0
    assert await health.models_check() == [] and sent == []
    anthropic_mock.reset()
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED)
    await check()
    anthropic_mock.fail("GET /v1/models", status=503, times=None)
    await check()  # unknown today: yesterday's finding stays, without a second notification
    assert len(await health.models_check()) == 1 and len(sent) == 1


async def test_lesson7_choosing_another_model_clears_the_warning_and_requeues_paused_jobs(
    configured: TranslationSettings, anthropic_mock: LlmMockServer, sent: list[Notification]
) -> None:
    """Lesson 7: the requeued job keeps its completed batches; only its translation snapshot
    takes the live settings, so it resumes with the new model where it stopped."""
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED)
    await check()
    snapshot = {
        "translation": configured.model_dump(mode="json") | {"price_table": []},
        "languages": {"kept": True},
    }
    paused = await make_job(
        "paused",
        type="generate",
        lane="media",
        payload={"videoPath": "/media/invented.mkv"},
        pause_reason=PauseReason.MODEL_UNAVAILABLE,
        error_code="model_unavailable",
        error_message=f"model {MODEL} is no longer offered; choose another in Settings → ...",
        snapshot=snapshot,
    )
    by_user = await make_job("paused", pause_reason=PauseReason.USER)
    async with session_scope() as session:
        session.add(
            JobBatch(job_id=paused.id, stage="translate", batch_index=0, first_item=0,
                     last_item=9, status="completed")
        )  # fmt: skip
    await save(
        configured, models={"translation": {"provider": "anthropic", "model": "claude-next-2"}}
    )
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED)
    result = await check()
    assert (result.problems, result.resumed) == (0, 1)
    assert await health.models_check() == []
    job = await job_row(paused.id)
    assert (job.status, job.pause_reason, job.error_message) == ("queued", None, None)
    assert job.snapshot is not None
    assert job.snapshot["translation"]["models"]["translation"]["model"] == "claude-next-2"
    assert job.snapshot["translation"]["price_table"] != []  # the live price table
    assert job.snapshot["translation"]["anthropic"]["api_key"] is None  # never stored
    assert job.snapshot["languages"] == {"kept": True}
    async with session_scope() as session:
        batches = list(await session.scalars(sa.select(JobBatch).where(JobBatch.job_id == job.id)))
    assert [(b.batch_index, b.status) for b in batches] == [(0, "completed")]
    assert (await job_row(by_user.id)).status == "paused"  # other pauses stay


async def test_a_save_during_the_list_request_is_checked_by_the_same_run(
    configured: TranslationSettings,
    anthropic_mock: LlmMockServer,
    sent: list[Notification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A save while the run waits on its list request finds the run going (``run_task_now``
    dedupes): the run checks the saved models before it records anything."""
    paused = await make_job("paused", pause_reason=PauseReason.MODEL_UNAVAILABLE, snapshot={})
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED, times=None)
    real = model_check._models_of
    checked: list[str] = []

    async def models_of(
        provider: ProviderName, settings: TranslationSettings
    ) -> list[ModelInfo] | None:
        checked.append(settings.models.translation.model)
        if len(checked) == 1:  # the user chooses another model while the request is out
            new = {"translation": {"provider": "anthropic", "model": "claude-next-2"}}
            await save(configured, models=new)
        return await real(provider, settings)

    monkeypatch.setattr(model_check, "_models_of", models_of)
    result = await check()
    assert checked == [MODEL, "claude-next-2"]
    assert (result.problems, result.resumed) == (0, 1)
    assert await health.models_check() == [] and sent == []
    assert (await job_row(paused.id)).status == "queued"


async def test_a_save_while_the_notification_is_sent_is_checked_by_the_same_run(
    configured: TranslationSettings,
    anthropic_mock: LlmMockServer,
    sent: list[Notification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A save while the run waits on a notification (a slow target) also finds the run going:
    the run checks the saved models before it returns, so the warning clears and the paused
    job resumes now, not at the next daily run."""
    paused = await make_job("paused", pause_reason=PauseReason.MODEL_UNAVAILABLE, snapshot={})
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED, times=None)
    real = model_check._notify

    async def notify(problem: model_check.ModelProblem) -> None:
        await real(problem)
        new = {"translation": {"provider": "anthropic", "model": "claude-next-2"}}
        await save(configured, models=new)

    monkeypatch.setattr(model_check, "_notify", notify)
    result = await check()
    assert (result.problems, result.resumed) == (0, 1)
    assert await health.models_check() == [] and len(sent) == 1
    assert (await job_row(paused.id)).status == "queued"


async def test_fixing_one_of_two_missing_models_requeues_the_jobs_that_can_run(
    configured: TranslationSettings, anthropic_mock: LlmMockServer, sent: list[Notification]
) -> None:
    """The translation and fusion models are both gone; the user replaces only the translation
    model. The jobs are requeued: a non-Hybrid job runs, a Hybrid one pauses again at select."""
    fusion = {"provider": "anthropic", "model": "claude-gone-fusion"}
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED, times=None)
    await save(configured, models={"translation": {"provider": "anthropic", "model": MODEL},
                                   "fusion": fusion})  # fmt: skip
    assert (await check()).resumed == 0  # the translation model is missing: nothing can run
    paused = await make_job("paused", pause_reason=PauseReason.MODEL_UNAVAILABLE, snapshot={})
    await save(
        configured,
        models={"translation": {"provider": "anthropic", "model": "claude-next-2"},
                "fusion": fusion},
    )  # fmt: skip
    result = await check()
    assert (result.problems, result.resumed) == (1, 1)
    assert (await job_row(paused.id)).status == "queued"


async def test_resume_takes_the_live_translation_settings_only_after_a_model_pause(
    configured: TranslationSettings,
) -> None:
    old = {"translation": {"models": {"translation": {"provider": "anthropic", "model": "x"}}}}
    gone = await make_job("paused", pause_reason=PauseReason.MODEL_UNAVAILABLE, snapshot=old)
    user = await make_job("paused", pause_reason=PauseReason.USER, snapshot=old)
    await queue.resume(gone.id)
    await queue.resume(user.id)
    live = (await job_row(gone.id)).snapshot
    assert live is not None and live["translation"]["models"]["translation"]["model"] == MODEL
    assert (await job_row(user.id)).snapshot == old


async def test_ensure_available_pauses_only_jobs_that_use_a_missing_model(
    configured: TranslationSettings, anthropic_mock: LlmMockServer, sent: list[Notification]
) -> None:
    fusion = {"provider": "anthropic", "model": "claude-gone-fusion"}
    await save(
        configured,
        models={"translation": {"provider": "anthropic", "model": MODEL}, "fusion": fusion},
    )
    anthropic_mock.fail("GET /v1/models", status=200, body=page({"id": MODEL}))
    await check()
    settings = TranslationSettings.model_validate(
        configured.model_dump() | {"models": {"translation": {"provider": "anthropic",
                                                              "model": MODEL},
                                              "fusion": fusion}}
    )  # fmt: skip
    await model_check.ensure_available(settings, hybrid=False)  # fusion unused
    with pytest.raises(ModelUnavailable, match="claude-gone-fusion is no longer offered"):
        await model_check.ensure_available(settings, hybrid=True)


async def test_model_not_found_pauses_the_job_and_runs_the_check(
    job_runner: JobRunner,
    configured: TranslationSettings,
    anthropic_mock: LlmMockServer,
    sent: list[Notification],
) -> None:
    maintenance.register()

    async def handler(ctx: JobContext) -> None:
        raise ModelUnavailable(MODEL)  # what a provider raises when a request finds it gone

    registry.register(JobType.PROBE, handler)
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED, times=None)
    ref = await queue.enqueue(
        JobType.PROBE,
        ProbePayload(video_path="/media/a.mkv"),
        title="a",
        requested_by=RequestedBy.API,
    )
    job = await wait_status(ref.id, "paused", "failed")
    assert (job.pause_reason, job.error_code) == ("model_unavailable", "model_unavailable")
    assert job.error_message == (
        f"model {MODEL} is no longer offered; choose another in Settings → Translation"
    )

    await wait_for(model_check_finished, timeout=10)
    # A failed check fails here, with its error in the diff.
    assert [(c.status, c.error_message) for c in await model_checks()] == [
        (JobStatus.COMPLETED, None)
    ]
    assert await health.models_check()
    assert len(sent) == 1


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_saving_the_translation_settings_runs_the_check_and_refreshes_health(
    client: httpx2.AsyncClient,
    app: FastAPI,
    anthropic_mock: LlmMockServer,
    anthropic_url: str,
    sent: list[Notification],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "DEBOUNCE_S", 0.05)
    anthropic_mock.fail("GET /v1/models", status=200, body=RETIRED, times=None)
    body = {
        "anthropic": {"apiKey": "sk-ant-test", "baseUrl": anthropic_url},
        "models": {"translation": {"provider": "anthropic", "model": MODEL}},
    }
    saved = await client.put("/api/v1/settings/translation", json=body)
    assert saved.status_code == 200, saved.text

    await wait_for(model_check_finished, timeout=10)
    assert [(c.status, c.error_message) for c in await model_checks()] == [
        (JobStatus.COMPLETED, None)
    ]

    async def warned() -> bool:  # health refreshes in the background after the check finishes
        entries = (await client.get("/api/v1/system/health")).json()
        return any(e["source"] == "models" for e in entries)

    await wait_for(warned, timeout=10)
    entries = (await client.get("/api/v1/system/health")).json()
    [warning] = [e for e in entries if e["source"] == "models"]
    assert warning["type"] == "warning" and "claude-next-2" in warning["message"]
    assert [n.event for n in sent] == [NotificationEvent.MODEL_RETIREMENT]

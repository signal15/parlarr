"""Task ``model_check``: once a day, ask each provider used by ``translation.models`` whether it
still offers the configured models (issue #11).

Each configured model (the translation model, and the Hybrid fusion and review models when they
are set; empty, they are the translation model) is looked up in its provider's model list
(``LlmProvider.list_models``). A model the list no longer offers, or one Anthropic lists as
deprecated, is a problem: the health refresher shows each as a warning on System → Status, and
a problem found for the first time sends one ``model_retirement`` notification. While a model is
missing, the select stage pauses the jobs that would use it (``model_unavailable``), so they do
not fail one by one; a run that finds the translation and review models offered requeues them
with the live translation settings (``queue.refresh_translation``), and a job whose Hybrid fusion
model is still missing pauses again. A list that cannot be fetched (no key, no server, an
HTTP error) never counts as a missing model: that model keeps what the last run found.

Parlarr never switches models itself: a warning names the newest active model of the same line
when the list says so (Anthropic sends the line, also for retired models), and the user chooses.

The result is kept in ``app_state`` under ``model_check``. A save of Settings → Translation runs
the task at once (``rerun_on``), and so does a job that finds its model gone during a request.
"""

import logging
from datetime import UTC, datetime
from typing import Literal

import sqlalchemy as sa
from pydantic import Field, ValidationError

from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.models.core import AppState
from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.integrations import subscribers
from parlarr.integrations.notifications import Notification, NotificationEvent
from parlarr.jobs import queue, scheduler
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import JobStatus, PauseReason
from parlarr.settings.sections.translation import ModelRef, ProviderName, TranslationSettings
from parlarr.settings.service import get_service
from parlarr.translate.base import (
    ModelInfo,
    ModelUnavailable,
    TransientError,
    TranslationError,
    offered,
)
from parlarr.translate.providers import build_provider

log = logging.getLogger(__name__)

TASK_NAME = "model_check"
STATE_KEY = "model_check"
INTERVAL_MINUTES = 24 * 60
FIRST_CHECK_MINUTES = 15  # after the first start-up; a save of the section runs it at once
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

type Task = Literal["translation", "fusion", "review"]
TASK_LABELS: dict[str, str] = {
    "translation": "Translation model",
    "fusion": "Hybrid fusion model",
    "review": "Review model",
}
PROVIDER_LABELS: dict[str, str] = {
    "anthropic": "Anthropic",
    "openai_compatible": "the OpenAI-compatible server",
}


class ModelProblem(CamelModel):
    task: Task
    provider: ProviderName
    model: str
    status: Literal["missing", "deprecated"]
    retires_at: datetime | None = None  # deprecated models with a scheduled retirement
    suggestion: str | None = None  # the newest active model of the same line

    @property
    def key(self) -> tuple[str, str, str, str]:
        return self.task, self.provider, self.model, self.status

    @property
    def message(self) -> str:
        text = f"{TASK_LABELS[self.task]} {self.model}"
        if self.status == "missing":
            text += f" is no longer offered by {PROVIDER_LABELS[self.provider]}"
        else:
            text += " is deprecated"
            if self.retires_at is not None:
                text += f" and retires on {self.retires_at:%Y-%m-%d}"
        text += "; choose another in Settings → Translation"
        if self.suggestion:
            text += f" (the newest model of its line is {self.suggestion})"
        return text


class ModelCheckState(CamelModel):
    problems: list[ModelProblem] = Field(default_factory=list)


class ModelCheckResult(CamelModel):
    problems: int
    resumed: int


def configured(settings: TranslationSettings) -> list[tuple[Task, ModelRef]]:
    models = settings.models
    refs: list[tuple[Task, ModelRef]] = [("translation", models.translation)]
    if models.fusion is not None:
        refs.append(("fusion", models.fusion))
    if models.review is not None:
        refs.append(("review", models.review))
    return refs


def newest_of_line(models: list[ModelInfo], model: str) -> str | None:
    """The newest active model of ``model``'s line, if the list names its line."""
    line = next((m.line for m in models if m.id == model), None)
    if line is None:
        return None
    same = [m for m in models if m.line == line and m.lifecycle == "active" and m.id != model]
    newest = max(same, key=lambda m: m.created_at or EPOCH, default=None)
    return newest.id if newest else None


def problem_for(task: Task, ref: ModelRef, models: list[ModelInfo]) -> ModelProblem | None:
    info = next((m for m in models if m.id == ref.model), None)
    if not offered(models, ref.model):
        status: Literal["missing", "deprecated"] = "missing"
    elif info is not None and info.lifecycle == "deprecated":
        status = "deprecated"
    else:
        return None
    return ModelProblem(
        task=task,
        provider=ref.provider,
        model=ref.model,
        status=status,
        retires_at=info.retires_at if info is not None and status == "deprecated" else None,
        suggestion=newest_of_line(models, ref.model),
    )


async def load_state() -> ModelCheckState:
    async with session_scope() as session:
        row = await session.get(AppState, STATE_KEY)
    if row is None:
        return ModelCheckState()
    try:
        return ModelCheckState.model_validate_json(row.value)
    except ValidationError:
        return ModelCheckState()


async def _save_state(state: ModelCheckState) -> None:
    value = state.model_dump_json(by_alias=True)
    async with session_scope() as session:
        row = await session.get(AppState, STATE_KEY)
        if row is None:
            session.add(AppState(key=STATE_KEY, value=value))
        else:
            row.value = value


async def _models_of(
    provider: ProviderName, settings: TranslationSettings
) -> list[ModelInfo] | None:
    """The provider's model list, or None when it cannot be fetched."""
    try:
        client = build_provider(provider, settings)
    except TranslationError:  # no key or no base URL: nothing to check
        return None
    try:
        return await client.list_models()
    except (TranslationError, TransientError) as exc:
        log.info("model check: the %s model list could not be fetched: %s", provider, exc)
        return None
    finally:
        await client.aclose()


async def _notify(problem: ModelProblem) -> None:
    what = "no longer offered" if problem.status == "missing" else "deprecated"
    await subscribers.notify(
        Notification(
            event=NotificationEvent.MODEL_RETIREMENT,
            title=f"{TASK_LABELS[problem.task]} {what}: {problem.model}",
            message=problem.message + ".",
        )
    )


async def requeue_paused() -> int:
    """Requeue the jobs paused with ``model_unavailable``, each with the live translation
    settings in its snapshot; a job whose model is still missing pauses again."""
    async with session_scope() as session:
        ids = list(
            await session.scalars(
                sa.select(Job.id)
                .where(
                    Job.status == JobStatus.PAUSED,
                    Job.pause_reason == PauseReason.MODEL_UNAVAILABLE,
                )
                .order_by(Job.priority.desc(), Job.id)
            )
        )
    resumed = 0
    for job_id in ids:
        job = await queue.transition(
            job_id,
            (JobStatus.PAUSED,),
            queue.refresh_translation,
            status=JobStatus.QUEUED,
            pause_reason=None,
            not_before=None,
            error_code=None,
            error_message=None,
        )
        resumed += job is not None
    return resumed


async def run(ctx: JobContext) -> ModelCheckResult:
    while True:
        settings = get_service().get_cached(TranslationSettings)
        result = await _check(ctx, settings)
        # A save while this run was going found it already running (run_task_now dedupes), so
        # it gets no check of its own: check the saved settings now. This test comes after the
        # notifications and the requeue, since a save can land while they wait.
        if result is not None and not _changed(settings):
            return result


def _changed(settings: TranslationSettings) -> bool:
    return get_service().get_cached(TranslationSettings) != settings


async def _check(ctx: JobContext, settings: TranslationSettings) -> ModelCheckResult | None:
    """Check ``settings``; None when they were replaced during the list requests, before
    anything is recorded or notified for models that are no longer configured."""
    refs = configured(settings)
    lists: dict[str, list[ModelInfo] | None] = {}
    for provider in dict.fromkeys(ref.provider for _, ref in refs):
        await ctx.checkpoint()
        lists[provider] = await _models_of(provider, settings)
    if _changed(settings):
        return None
    previous = await load_state()
    problems: list[ModelProblem] = []
    for task, ref in refs:
        models = lists[ref.provider]
        if models is None:  # unknown: keep what the last run found for this model
            same = (task, ref.provider, ref.model)
            problems += [p for p in previous.problems if p.key[:3] == same]
        elif (problem := problem_for(task, ref, models)) is not None:
            problems.append(problem)
    await _save_state(ModelCheckState(problems=problems))
    known = {p.key for p in previous.problems}
    for problem in problems:
        if problem.key not in known:
            await _notify(problem)
    try:  # a model every job uses is missing: each paused job would pause again
        await ensure_available(settings, hybrid=False)
    except ModelUnavailable:
        return ModelCheckResult(problems=len(problems), resumed=0)
    # A missing Hybrid fusion model pauses only the Hybrid jobs again, at their select stage.
    return ModelCheckResult(problems=len(problems), resumed=await requeue_paused())


async def ensure_available(settings: TranslationSettings, *, hybrid: bool) -> None:
    """Raise ``ModelUnavailable`` when the last check found a model this job uses missing: its
    translation and review models, and its fusion model when the plan is Hybrid. Called by the
    select stage, so the job pauses before any transcription or LLM spend."""
    models = settings.models
    used = [models.translation, models.review or models.translation]
    if hybrid:
        used.append(models.fusion or models.translation)
    keys = {(ref.provider, ref.model) for ref in used}
    for problem in (await load_state()).problems:
        if problem.status == "missing" and (problem.provider, problem.model) in keys:
            raise ModelUnavailable(problem.model)


async def on_model_gone(model: str) -> None:
    """A job found ``model`` gone during a request: run the check now, unless it already knows
    (the select stage paused the job on its finding)."""
    state = await load_state()
    if any(p.model == model and p.status == "missing" for p in state.problems):
        return
    try:
        await scheduler.run_task_now(TASK_NAME)
    except NotFound:  # not registered (a process without the maintenance tasks)
        log.info("model check is not registered; %s stays unchecked", model)

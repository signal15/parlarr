"""The generate job: runs the stages in order with persisted stage state and resumes from the
first incomplete stage and batch (01-architecture.md sections 4.3 and 4.6, 02-contracts.md
section 6.1)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import cast

import sqlalchemy as sa

from parlarr.core.errors import NotFound, ParlarrError
from parlarr.core.languages import get_language
from parlarr.core.logging import log_context
from parlarr.core.models import Cue, CueFlag
from parlarr.core.paths import PathNotAllowedError, resolve_within
from parlarr.db.models.jobs import Job
from parlarr.db.models.pipeline import CueSet
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.context import (
    BudgetPaused,
    JobCancelled,
    JobContext,
    JobPauseRequested,
    ShutdownRequested,
    StageState,
    work_dir_of,
)
from parlarr.jobs.costs import to_usd
from parlarr.jobs.payloads import GeneratePayload, RequestedBy, StageStatus
from parlarr.pipeline.context import StageContext, WorkDir, load_snapshot
from parlarr.pipeline.cuestore import load_cues
from parlarr.pipeline.models import REVIEW_FLAGS, GenerateResult
from parlarr.pipeline.select import library_title
from parlarr.pipeline.stages import (
    GENERATE_STAGES,
    RERENDER_STAGES,
    STAGE_WEIGHTS,
    Stage,
    StageId,
)
from parlarr.pipeline.stages.acquire import AcquireStage
from parlarr.pipeline.stages.clean import CleanStage
from parlarr.pipeline.stages.fuse import FuseStage
from parlarr.pipeline.stages.probe import ProbeStage
from parlarr.pipeline.stages.render import RenderStage
from parlarr.pipeline.stages.segment import SegmentStage
from parlarr.pipeline.stages.select import SelectStage
from parlarr.pipeline.stages.transcribe import TranscribeStage
from parlarr.pipeline.stages.translate import TranslateStage
from parlarr.pipeline.stages.transliterate import TransliterateStage
from parlarr.pipeline.stages.verify import VerifyStage
from parlarr.pipeline.stages.write import WriteStage
from parlarr.settings.sections.sources import SourceKind
from parlarr.transcribe import TranscriptionError
from parlarr.translate.base import ModelUnavailable

log = logging.getLogger(__name__)

__all__ = ["GENERATE_STAGES", "STAGES", "STAGE_WEIGHTS", "StageId", "run_generate"]

# Explicit map; PR-18 adds StageId.FUSE, PR-22 StageId.TRANSLITERATE. Ids without an entry are
# marked skipped.
STAGES: dict[StageId, Stage] = {
    StageId.PROBE: ProbeStage(),
    StageId.SELECT: SelectStage(),
    StageId.TRANSCRIBE: TranscribeStage(),
    StageId.ACQUIRE: AcquireStage(),
    StageId.FUSE: FuseStage(),
    StageId.SEGMENT: SegmentStage(),
    StageId.CLEAN: CleanStage(),
    StageId.TRANSLATE: TranslateStage(),
    StageId.TRANSLITERATE: TransliterateStage(),
    StageId.VERIFY: VerifyStage(),
    StageId.RENDER: RenderStage(),
    StageId.WRITE: WriteStage(),
}

_CONTROL = (
    JobCancelled,
    JobPauseRequested,
    ShutdownRequested,
    BudgetPaused,
    ModelUnavailable,  # a pause (issue #11): the stage row stays pending, not failed
    asyncio.CancelledError,
)


def _included(ctx: StageContext, ids: tuple[StageId, ...]) -> tuple[StageId, ...]:
    """Stages counted in overall progress: registered ones that apply to the plan."""
    if ctx.plan is None:
        return tuple(s for s in ids if s in STAGES)
    return tuple(s for s in ids if s in STAGES and STAGES[s].applies(ctx))


def _artefacts_valid(ctx: StageContext, stage: Stage, state: StageState) -> bool:
    names = (*stage.artefacts, *((state.data or {}).get("artefacts") or ()))
    return all(ctx.work.valid(name) for name in names)


async def _reset(job: JobContext, states: dict[str, StageState]) -> None:
    """The work dir is gone: every stage and batch starts again (section 4.6 step 2)."""
    for name, state in states.items():
        if state.status is not StageStatus.PENDING:
            await job.set_stage(name, StageStatus.PENDING)
        for batch in await job.batches(name):
            if batch.status is not StageStatus.PENDING:
                await job.set_batch(name, batch.batch_index, StageStatus.PENDING)


async def _walk(ctx: StageContext, ids: tuple[StageId, ...], states: dict[str, StageState]) -> None:
    job = ctx.job
    invalidated = False  # a completed stage is re-run: every later stage runs again too
    ctx.included = _included(ctx, ids)
    for sid in ids:
        if sid is StageId.SELECT:  # after probe, which stores the runtime the estimate needs
            await _seed_eta(ctx, ids, states)
        ctx.stage = sid
        state = states[sid]
        stage = STAGES.get(sid)
        if stage is None:  # fuse before PR-18, transliterate before PR-22
            if state.status is not StageStatus.SKIPPED:
                await job.set_stage(sid, StageStatus.SKIPPED)
            continue
        done = state.status in (StageStatus.COMPLETED, StageStatus.SKIPPED)
        if (
            done
            and not invalidated
            and (state.status is StageStatus.SKIPPED or _artefacts_valid(ctx, stage, state))
        ):
            ctx.results[sid] = state.data or {}
            if sid is StageId.VERIFY:
                ctx.cue_set_id = (state.data or {}).get("cueSetId")
            ctx.finished.add(sid)
            ctx.included = _included(ctx, ids)
            continue
        invalidated = invalidated or done
        if not stage.applies(ctx):
            await job.set_stage(sid, StageStatus.SKIPPED)
            ctx.included = _included(ctx, ids)
            continue
        await job.set_stage(sid, StageStatus.RUNNING)
        ctx.progress(0.0)
        try:
            with log_context(stage=sid):
                data = await stage.run(ctx)
        except _CONTROL:
            raise
        except Exception as exc:
            if not _falls_back(ctx, sid, exc):
                await job.set_stage(sid, StageStatus.FAILED, error=str(exc) or type(exc).__name__)
                raise
            await _fall_back(ctx, exc, ids)
            continue
        await job.set_stage(sid, StageStatus.COMPLETED, data=data)
        ctx.results[sid] = data or {}
        ctx.finished.add(sid)
        ctx.included = _included(ctx, ids)


# The pre-run estimate of a generate job in seconds per stage id. library.jobs registers
# library.estimates.stage_seconds at start-up (pipeline may not import library); without it the
# ETA follows the progress rate.
StageEstimator = Callable[[GeneratePayload], Awaitable[Mapping[str, float]]]
_estimator: StageEstimator | None = None


def set_estimator(estimator: StageEstimator | None) -> None:
    global _estimator
    _estimator = estimator


async def _seed_eta(
    ctx: StageContext, ids: tuple[StageId, ...], states: dict[str, StageState]
) -> None:
    """Seed the queue ETA with the estimate of the stages still to run (issue #174)."""
    if _estimator is None:
        return
    try:
        seconds = await _estimator(ctx.payload)
    except Exception as exc:
        name = type(exc).__name__  # not the message: it may hold a media path
        log.warning("job %s has no pre-run estimate for its ETA (%s)", ctx.job.job_id, name)
        return
    ended = (StageStatus.COMPLETED, StageStatus.SKIPPED)
    todo = [s for s in ids if s not in ctx.finished and states[s].status not in ended]
    ctx.job.set_estimate({s: seconds.get(s, 0.0) for s in todo})


def _falls_back(ctx: StageContext, sid: StageId, exc: Exception) -> bool:
    """The transcription server failed after its own retries (connection error, timeout or an
    HTTP 429/5xx answer): the first such failure of a run moves on to another source (D-A9)."""
    return (
        sid is StageId.TRANSCRIBE
        and isinstance(exc, TranscriptionError)
        and exc.retryable
        and ctx.transcription_failure is None
    )


async def _fall_back(ctx: StageContext, error: Exception, ids: tuple[StageId, ...]) -> None:
    """Re-run select once with transcription unavailable and continue with the next enabled
    source of the priority list; the transcribe stage is marked skipped and keeps the reason as
    its message, and the job gets a warning. With no other source the transcribe stage fails
    with the original error's retry behaviour and an error naming every kind's reason; its
    message (and the job's progress message) is the transcription failure."""
    job = ctx.job
    failure = ctx.transcription_failure = f"transcription failed during the job ({error})"
    try:
        with log_context(stage=StageId.SELECT):
            data = await STAGES[StageId.SELECT].run(ctx)  # progress stays on the transcribe row
    except _CONTROL:
        raise
    except Exception as exc:
        if getattr(exc, "code", None) == "source_unavailable":  # it lists every kind's reason
            exc = TranscriptionError(f"no other source can be used instead: {exc}", retryable=True)
        # The stage row and the job show why transcription failed, not the select re-run's
        # "checking subtitle tracks".
        ctx.progress(0.0, failure)
        await job.set_stage(StageId.TRANSCRIBE, StageStatus.FAILED, error=str(exc))
        raise exc from error
    reason = f"{failure}; continuing with {ctx.need_plan().primary.label}"
    # The first plan's "uses Whisper alone" note is no longer true: the new plan has no Whisper,
    # and the fallback warning names the source the job continues with.
    job.drop_warning("hybrid_skipped")
    ctx.warn("transcription_fallback", reason)
    ctx.included = _included(ctx, ids)  # transcribe (and fuse) no longer count
    ctx.progress(0.0, reason)
    await job.set_stage(StageId.TRANSCRIBE, StageStatus.SKIPPED)
    await job.set_stage(StageId.SELECT, StageStatus.COMPLETED, data=data)
    ctx.results[StageId.SELECT] = data or {}


def _canonical(payload: GeneratePayload, roots: list[str], trusted: bool) -> str:
    """The video's real path: confined to the library roots unless the job came from the CLI
    (operator-trusted, 01-architecture.md section 8)."""
    if trusted:
        return str(Path(payload.video_path).resolve())
    try:
        return str(resolve_within(payload.video_path, roots))
    except PathNotAllowedError as exc:
        raise ParlarrError(str(exc), code="path_not_allowed") from None


async def run_generate(ctx: JobContext) -> GenerateResult:
    job = ctx
    payload = cast(GeneratePayload, job.payload)
    async with session_scope() as session:
        row = await queue.get_job(session, job.job_id)
        trusted = row.requested_by == RequestedBy.CLI
    rerender = payload.from_cue_set_id is not None
    ids = RERENDER_STAGES if rerender else GENERATE_STAGES
    had_work_dir = work_dir_of(job.job_id).is_dir()  # job.work_dir creates it
    await job.init_stages(ids)
    states = {s.stage: s for s in await job.stages()}
    if not had_work_dir and any(s.status is not StageStatus.PENDING for s in states.values()):
        await _reset(job, states)
        states = {s.stage: s for s in await job.stages()}
    snapshot = await load_snapshot(job)
    payload = payload.model_copy(
        update={"video_path": _canonical(payload, snapshot.media_management.library_roots, trusted)}
    )
    stage_ctx = StageContext(job, payload, snapshot, WorkDir(job.work_dir), trusted=trusted)
    stage_ctx.title = await library_title(payload.video_path)
    if await queue.is_blocklisted(payload.video_path, payload.language):
        stage_ctx.warn(
            "blocklisted", "This file is on the blocklist; it runs because it was requested"
        )
    if rerender:
        async with session_scope() as session:
            cue_set = await session.get(CueSet, payload.from_cue_set_id)
        if cue_set is None:
            raise NotFound(f"cue set {payload.from_cue_set_id} does not exist")
        stage_ctx.language = get_language(cue_set.language)
        stage_ctx.cue_set_id = cue_set.id
    try:
        await _walk(stage_ctx, ids, states)
    finally:
        await stage_ctx.aclose()
    return await _result(stage_ctx)


async def _result(ctx: StageContext) -> GenerateResult:
    language, cue_set_id = ctx.need_language(), ctx.cue_set_id
    if cue_set_id is None:
        raise ParlarrError("the job finished without a cue set", code="internal_error")
    async with session_scope() as session:
        cues: list[Cue] = await load_cues(cue_set_id, session)
        source_kind = await session.scalar(
            sa.select(CueSet.source_kind).where(CueSet.id == cue_set_id)
        )
        cost = await session.scalar(sa.select(Job.cost_microusd).where(Job.id == ctx.job.job_id))
    outputs: list[str] = ctx.results.get(StageId.WRITE, {}).get("outputs", [])
    return GenerateResult(
        language=language.code,
        source_kind=SourceKind(source_kind or ctx.need_plan().primary.kind),
        cue_set_id=cue_set_id,
        cue_count=len(cues),
        flagged_count=sum(1 for c in cues if REVIEW_FLAGS.intersection(c.flags)),
        needs_gloss_count=sum(1 for c in cues if CueFlag.NEEDS_GLOSS in c.flags),
        outputs=outputs,
        cost_usd=to_usd(cost or 0),
    )

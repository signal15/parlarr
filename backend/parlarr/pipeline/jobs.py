"""Job handlers of the pipeline: ``generate`` (the stage runner) and ``probe`` (library probe
jobs: ffprobe plus gate verdicts that read the text sidecars and mark embedded text tracks
provisional). ``register`` is called from ``api/lifespan.py`` and by the CLI."""

import asyncio
from pathlib import Path
from typing import cast

from parlarr.core.errors import ParlarrError
from parlarr.core.paths import PathNotAllowedError, resolve_within
from parlarr.db.session import session_scope
from parlarr.jobs import queue, registry
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import JobType, ProbePayload, RequestedBy, Resource, StageStatus
from parlarr.pipeline.context import live_snapshot
from parlarr.pipeline.runner import run_generate
from parlarr.pipeline.select import evaluate, probe_video, save_verdicts, sidecar_cues
from parlarr.sources.models import ProbeResult


async def run_probe(ctx: JobContext) -> ProbeResult:
    job = ctx
    payload = cast(ProbePayload, job.payload)
    snapshot = live_snapshot()
    async with session_scope() as session:
        trusted = (await queue.get_job(session, job.job_id)).requested_by == RequestedBy.CLI
    try:
        video = (
            await asyncio.to_thread(Path(payload.video_path).resolve)
            if trusted
            else resolve_within(payload.video_path, snapshot.media_management.library_roots)
        )
    except PathNotAllowedError as exc:
        raise ParlarrError(str(exc), code="path_not_allowed") from None
    await job.init_stages(["probe"])
    await job.set_stage("probe", StageStatus.RUNNING)
    async with job.resource(Resource.FFMPEG):
        result = await probe_video(video)
    cues = await sidecar_cues(result)
    languages = payload.languages or [item.code for item in snapshot.languages.learning_languages]
    for language in languages:
        verdicts = evaluate(result, language, snapshot, *cues, ocr_ok=False)
        await save_verdicts(result.video_path, language, verdicts)
    await job.set_stage("probe", StageStatus.COMPLETED, data={"languages": languages})
    return result


def register() -> None:
    registry.register(JobType.GENERATE, run_generate)
    registry.register(JobType.PROBE, run_probe)

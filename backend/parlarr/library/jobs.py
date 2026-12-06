"""Library job handlers and scheduled tasks, registered from ``api/lifespan.py``
(01-architecture.md section 2.1 step 9). Add-only file: PR-16 and PR-17 add registration lines."""

from parlarr.core import events
from parlarr.db.session import session_scope
from parlarr.jobs import registry, scheduler
from parlarr.jobs.context import JobContext
from parlarr.jobs.payloads import AutoGeneratePayload, JobType, LibrarySyncPayload
from parlarr.library import estimates, overrides, recommend, rules
from parlarr.library.sync import SyncResult, library_sync
from parlarr.pipeline import runner, select


async def run_library_sync(ctx: JobContext) -> SyncResult:
    payload = LibrarySyncPayload.model_validate(ctx.payload.model_dump())
    if payload.connection_id is not None and payload.series_arr_id is not None:
        return await library_sync.sync_series(payload.connection_id, payload.series_arr_id)
    if payload.connection_id is not None and payload.movie_arr_id is not None:
        return await library_sync.sync_movie(payload.connection_id, payload.movie_arr_id)
    # A sync of every connection (the scheduled task's payload) turns full once a day, so
    # changes incremental sync cannot see are picked up as well (LibrarySync.full_due).
    full = payload.full or (payload.connection_id is None and library_sync.full_due())
    return await library_sync.sync(payload.connection_id, full=full, ctx=ctx)


async def run_recommendations_refresh(ctx: JobContext) -> events.RecommendationsNew:
    ctx.progress(stage="recommendations", stage_progress=0.0, overall=0.0)
    await ctx.checkpoint()
    async with session_scope() as session:
        result = await recommend.refresh(session)
        await ctx.checkpoint()  # a cancel or pause during the refresh rolls it back
    ctx.progress(stage="recommendations", stage_progress=1.0, overall=1.0)
    if result.count:
        events.bus.publish(events.EventType.RECOMMENDATIONS_NEW, result)
    return result


async def run_auto_generate(ctx: JobContext) -> rules.AutoGenerateResult:
    return await rules.run(AutoGeneratePayload.model_validate(ctx.payload.model_dump()), ctx)


def register() -> None:
    registry.register(JobType.LIBRARY_SYNC, run_library_sync)
    scheduler.register_task(
        "library_sync",
        JobType.LIBRARY_SYNC,
        title="Library sync (Sonarr and Radarr)",
        interval_minutes=6 * 60,
    )
    select.set_title_override_lookup(overrides.lookup)  # PR-16: per-title overrides
    runner.set_estimator(estimates.stage_seconds)  # issue #174: the queue ETA
    registry.register(JobType.RECOMMENDATIONS_REFRESH, run_recommendations_refresh)
    scheduler.register_task(
        "recommendations_refresh",
        JobType.RECOMMENDATIONS_REFRESH,
        title="Refresh recommendations",
        interval_minutes=12 * 60,
    )
    registry.register(JobType.AUTO_GENERATE, run_auto_generate)
    scheduler.register_task(
        "auto_generate",
        JobType.AUTO_GENERATE,
        title="Auto-generate rules",
        interval_minutes=24 * 60,
    )

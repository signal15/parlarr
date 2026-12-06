"""Start-up and shutdown order (01-architecture.md sections 2.1 and 2.2).

Add-only file: later PRs add one registration line each at the marked steps, in order.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI

from parlarr.api import auth, ws
from parlarr.api.routes import health, restart
from parlarr.core import events, ffmpeg
from parlarr.core.config import BootstrapConfig
from parlarr.core.logging import set_level, setup_logging
from parlarr.db import migrate
from parlarr.db.session import dispose_engine, init_engine
from parlarr.integrations import subscribers
from parlarr.jobs import maintenance, queue, scheduler, workers
from parlarr.jobs.maintenance import backup
from parlarr.library import jobs as library_jobs
from parlarr.library import probe_on_change, recommend, rules
from parlarr.pipeline import jobs as pipeline_jobs
from parlarr.settings import service as settings_service
from parlarr.settings.registry import load_sections
from parlarr.settings.sections.general import GeneralSettings

log = logging.getLogger(__name__)

# Before the lifespan exits, parlarr.cli.Server waits up to 1 s for WebSocket clients to drain
# (ws.hub.shutdown) and uvicorn waits up to 1 s for open connections. 1 + 1 + 6 s is the 8 s
# shutdown budget of section 2.2, inside the 10 s after which Docker sends SIGKILL.
SHUTDOWN_BUDGET_S = 6.0


def apply_log_level(config: BootstrapConfig) -> None:
    general = settings_service.get_service().get_cached(GeneralSettings)
    set_level(general.log_level or config.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    config: BootstrapConfig = app.state.config
    # 1. Bootstrap config (read by create_app) and the /config subdirectories.
    config.create_dirs()
    # 2. Staged restore, before anything opens the database (PR-15).
    restored = await backup.apply_staged_restore(config)
    # 3. Logging.
    setup_logging(config, config.log_level)
    if restored:
        log.warning("%s", restored)
    # 4. Database engine and migrations.
    engine = init_engine(config.database_url)
    await migrate.upgrade_to_head(engine)
    # 5. app_state: API key, session secret, instance id (created on first run).
    app.state.auth = await auth.load_state()
    app.state.limiter = auth.RateLimiter()
    auth.UNTRUSTED_PROXY_PEERS.clear()  # the health warnings last until restart
    auth.FORWARDER_PEERS.clear()
    # 6. Settings (registers stored secrets) and the general.log_level override.
    await settings_service.init(load_sections())
    apply_log_level(config)
    # 7. ffmpeg capabilities, probed once.
    try:
        app.state.ffmpeg = await ffmpeg.capabilities()
        if not app.state.ffmpeg.has_libass:
            log.warning("ffmpeg has no libass: live preview and burn-in tests are unavailable")
    except ffmpeg.FfmpegError as exc:
        app.state.ffmpeg = None
        log.warning("ffmpeg is not available: %s", exc)
    app.state.tesseract = None
    app.state.start_time = datetime.now(UTC)
    # 8. Event bus subscribers of this PR.
    unsubscribe = [
        events.bus.on(events.EventType.SETTINGS_UPDATED, _on_settings_updated(config)),
    ]
    # 9. Job handlers and scheduled tasks: pipeline.jobs.register (PR-10),
    #    library.jobs.register (PR-12, PR-17), jobs.maintenance.register (PR-09, PR-15).
    library_jobs.register()
    maintenance.register()
    pipeline_jobs.register()
    # 10. Crash recovery: jobs.queue.recover (PR-09).
    if requeued := await queue.recover():
        log.info("requeued %d job(s) that were running at the last shutdown", requeued)
    # 11. Worker lanes and scheduler: jobs.workers.start, jobs.scheduler.start (PR-09).
    await workers.start()
    await scheduler.start()
    # 12. Subscribers: integrations.subscribers.start (PR-12, PR-13),
    #     library.probe_on_change.start and the auto-rule import subscriber (PR-17).
    await subscribers.start()
    unsubscribe += [*probe_on_change.start(), *rules.start(), *recommend.start()]
    health.start(app)  # background health refresher (PR-15)
    log.info("%s started on port %s", app.title, config.port)
    try:
        yield
    finally:
        try:
            async with asyncio.timeout(SHUTDOWN_BUDGET_S):
                # 1. WebSocket clients get system.shutdown and close (1001).
                await ws.hub.shutdown()
                await _stop_tasks(unsubscribe, grace=True)
        except TimeoutError:
            # A job that ignores its checkpoints takes 1 s + 5 s in workers.stop, the whole
            # budget. The steps are idempotent: repeat them without graces, so every task is
            # cancelled and awaited before the engine goes (issue #82).
            log.error("shutdown exceeded %.0f s; continuing", SHUTDOWN_BUDGET_S)
            await _stop_tasks(unsubscribe, grace=False)
        # 5. Engine disposed; log handlers flushed. Shutdown carries on whatever fails here.
        try:
            await dispose_engine(engine)
        except Exception:
            log.exception("disposing the database engine failed")
        for handler in logging.getLogger().handlers:
            handler.flush()
        if getattr(app.state, "restart_requested", False):  # POST /system/restart (PR-15)
            restart.exec_self()


async def _stop_tasks(unsubscribe: list[Callable[[], None]], *, grace: bool) -> None:
    """Shutdown steps 2 to 4. Idempotent; without ``grace`` running jobs and event handlers are
    cancelled at once instead of being given time to finish."""
    # 2. Scheduler stops (PR-09).
    await scheduler.stop()
    # 3. Worker lanes stop; running jobs checkpoint or are cancelled after 5 s (PR-09).
    await workers.stop(workers.SHUTDOWN_GRACE_S if grace else 0)
    # 4. Subscribers stop; shared httpx clients close (PR-12, PR-13, PR-17).
    await health.stop()
    await subscribers.stop()
    #    Event handlers: none start from now on; the running ones (they use the database)
    #    finish or are cancelled, and are awaited before the engine goes, as is the
    #    recommendations' debounced refresh (issue #82).
    for stop in unsubscribe:
        stop()
    await events.bus.drain(events.DRAIN_GRACE_S if grace else 0)
    await recommend.stop()


def _on_settings_updated(config: BootstrapConfig) -> events.Handler:
    async def handler(event: events.Event) -> None:
        if event.data.get("section") == "general":
            apply_log_level(config)
            await backup.sync_schedule()

    return handler

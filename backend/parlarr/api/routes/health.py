"""``GET /api/v1/system/health`` and its background refresher (02-contracts.md section 13.2,
D-A23).

The route only reads the cache, so the sidebar badge never causes outbound requests. The refresher
recomputes the list at start-up, every 5 minutes and 10 s after ``settings.updated`` or
``connections.changed`` (debounced), running every check concurrently under a 10 s timeout:

1. fixed checks: ffmpeg with libass, tesseract when OCR is enabled, free space on ``/config`` (with
   the size of the job work folders), and one warning per translation model the daily model
   check found missing or deprecated (issue #11; a finished check refreshes the list too);
2. each ``SECTION_TESTERS`` entry whose section has been saved (``media_management`` names every
   library root that is missing, unreadable or not writable inside Parlarr's container);
3. each ``HEALTH_SOURCES`` entry (untrusted proxy peers, connections once PR-12 registers them).
"""

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from functools import partial

import sqlalchemy as sa
from fastapi import APIRouter, FastAPI

from parlarr.api.models import ERROR_RESPONSES, HealthCheck
from parlarr.api.routes import system
from parlarr.api.testers import HEALTH_SOURCES, SECTION_TESTERS
from parlarr.core import events
from parlarr.core.redact import redact
from parlarr.db.models.core import SettingsRow
from parlarr.db.session import session_scope
from parlarr.jobs.maintenance import cleanup, model_check
from parlarr.settings.sections.sources import SourceKind, SourcesSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)
router = APIRouter(prefix="/system", tags=["system"], responses=ERROR_RESPONSES)

CHECK_TIMEOUT_S = 10.0
REFRESH_INTERVAL_S = 300.0
DEBOUNCE_S = 10.0
LOW_SPACE_BYTES = 1024**3

type Check = Callable[[], Awaitable[list[HealthCheck]]]

_cache: list[HealthCheck] = []  # empty until the first refresh finishes
_task: asyncio.Task[None] | None = None
_debounce: asyncio.Task[None] | None = None
_wake: asyncio.Event | None = None
# Created by start() on the running loop; stop() never cancels the refresher mid-query.
_db_lock: asyncio.Lock | None = None
_unsubscribe: list[Callable[[], None]] = []


@router.get("/health", response_model=list[HealthCheck])
async def get_system_health() -> list[HealthCheck]:
    """Cached results of the last refresh; never makes an outbound request."""
    return list(_cache)


def _size(count: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if count < 1024:
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} TiB"


async def ffmpeg_check(app: FastAPI) -> list[HealthCheck]:
    caps = app.state.ffmpeg
    if caps is None:
        message = "ffmpeg was not found; media cannot be probed or subtitles extracted"
        return [HealthCheck(source="ffmpeg", type="error", message=message)]
    if not caps.has_libass:
        message = (
            f"ffmpeg {caps.version} has no libass: live preview and burn-in tests are unavailable"
        )
        return [HealthCheck(source="ffmpeg", type="warning", message=message)]
    return [HealthCheck(source="ffmpeg", type="ok", message=f"ffmpeg {caps.version} with libass")]


async def tesseract_check(app: FastAPI) -> list[HealthCheck]:
    sources = get_service().get_cached(SourcesSettings)
    if not any(item.kind is SourceKind.OCR and item.enabled for item in sources.priority):
        return []
    if getattr(app.state, "tesseract", None) is None:
        app.state.tesseract = await system.tesseract_info()
    info = app.state.tesseract
    if not info["available"]:
        message = "OCR is enabled but tesseract was not found"
        return [HealthCheck(source="tesseract", type="error", message=message)]
    return [HealthCheck(source="tesseract", type="ok", message=f"tesseract {info['version']}")]


def _disk_usage(app: FastAPI) -> tuple[int, int]:
    config = app.state.config
    free = shutil.disk_usage(config.config_dir).free
    return free, sum(work_dir.size for work_dir in cleanup.scan(config.work_dir))


async def disk_check(app: FastAPI) -> list[HealthCheck]:
    free, work = await asyncio.to_thread(_disk_usage, app)
    message = (
        f"{_size(free)} free on {app.state.config.config_dir}; job work folders use {_size(work)}"
    )
    level = "warning" if free < LOW_SPACE_BYTES else "ok"
    return [HealthCheck(source="disk", type=level, message=message)]


async def models_check() -> list[HealthCheck]:
    """The problems the last ``model_check`` run found; it makes no request itself."""
    state = await model_check.load_state()
    return [HealthCheck(source="models", type="warning", message=p.message) for p in state.problems]


async def tester_check(section: str) -> list[HealthCheck]:
    tester = SECTION_TESTERS[section]
    result = await tester(await get_service().get_by_name(section))
    level = "ok" if result.ok else "error"
    return [HealthCheck(source=section, type=level, message=redact(result.message))]


async def _guarded(source: str, check: Check) -> list[HealthCheck]:
    """Run one check under the timeout; a timeout or an exception becomes one error entry."""
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_S):
            return await check()
    except TimeoutError:
        message = f"no response within {CHECK_TIMEOUT_S:g} s"
    except Exception as exc:
        log.warning("health check %s failed", source, exc_info=True)
        message = redact(str(exc)) or type(exc).__name__
    return [HealthCheck(source=source, type="error", message=message)]


async def refresh(app: FastAPI) -> list[HealthCheck]:
    """Run every check concurrently and replace the cache."""
    saved: set[str] = set()
    if SECTION_TESTERS:
        async with _db_lock or asyncio.Lock(), session_scope() as session:
            saved = set(await session.scalars(sa.select(SettingsRow.section)))
    checks: list[tuple[str, Check]] = [
        ("ffmpeg", partial(ffmpeg_check, app)),
        ("tesseract", partial(tesseract_check, app)),
        ("disk", partial(disk_check, app)),
        ("models", models_check),
    ]
    checks += [(name, partial(tester_check, name)) for name in SECTION_TESTERS if name in saved]
    checks += list(HEALTH_SOURCES.items())
    # A TaskGroup, unlike gather, waits for every check when the refresh is cancelled, so no
    # check (some query the database) outlives health.stop() (issue #82).
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(_guarded(source, check)) for source, check in checks]
    _cache[:] = [entry for task in tasks for entry in task.result()]
    return list(_cache)


async def _run(app: FastAPI, wake: asyncio.Event) -> None:
    while True:
        wake.clear()
        try:
            await refresh(app)
        except Exception:
            log.exception("health refresh failed")
        try:
            async with asyncio.timeout(REFRESH_INTERVAL_S):
                await wake.wait()
        except TimeoutError:
            pass


async def _after_debounce(wake: asyncio.Event) -> None:
    await asyncio.sleep(DEBOUNCE_S)
    wake.set()


async def _on_change(event: events.Event) -> None:
    """One refresh 10 s after the first of a burst of changes."""
    global _debounce
    if _wake is not None and (_debounce is None or _debounce.done()):
        _debounce = asyncio.create_task(_after_debounce(_wake), name="health-debounce")


async def _on_task_finished(event: events.Event) -> None:
    if event.data.get("name") == model_check.TASK_NAME:
        await _on_change(event)


def start(app: FastAPI) -> None:
    """Start the refresher (start-up step 12); the first refresh runs in the background."""
    global _task, _wake, _db_lock
    _cache.clear()
    _wake, _db_lock = asyncio.Event(), asyncio.Lock()
    for event_type in (events.EventType.SETTINGS_UPDATED, events.EventType.CONNECTIONS_CHANGED):
        _unsubscribe.append(events.bus.on(event_type, _on_change))
    _unsubscribe.append(events.bus.on(events.EventType.TASK_FINISHED, _on_task_finished))
    _task = asyncio.create_task(_run(app, _wake), name="health-refresher")


async def stop() -> None:
    global _task, _debounce, _wake
    for unsubscribe in _unsubscribe:
        unsubscribe()
    _unsubscribe.clear()
    tasks = [task for task in (_task, _debounce) if task is not None]
    async with _db_lock or asyncio.Lock():
        for task in tasks:
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _task = _debounce = _wake = None

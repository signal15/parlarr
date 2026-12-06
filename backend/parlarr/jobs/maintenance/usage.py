"""Task ``usage_ping``: the anonymous daily ping that counts installations (brief D22, #97).

The body is exactly the ping contract shared with the collector (#96): ``schema``, a random
install ID, the version, the operating system, the architecture and whether Parlarr runs in the
official container image. Nothing else is sent: no media, titles, paths, settings, host names or
account data. The install ID and the UTC day of the last accepted ping are kept in ``app_state``
under ``usage_ping``. The ping is off while ``general.anonymous_usage`` is off or
``PARLARR_ANONYMOUS_USAGE=false`` is set, and until the setup wizard is finished: its last step
shows the switch and what is sent, so nothing goes out before the user has seen that.
"""

import logging
import platform
import uuid
from datetime import UTC, date, timedelta

import httpx2
from pydantic import ValidationError

from parlarr import APP_NAME, __version__
from parlarr.core import config, http
from parlarr.core.models import CamelModel
from parlarr.db.models.core import AppState
from parlarr.db.models.jobs import ScheduledTask
from parlarr.db.session import session_scope
from parlarr.jobs import payloads
from parlarr.jobs.context import JobContext
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

STATE_KEY = "usage_ping"
TASK_NAME = "usage_ping"
SETUP_KEY = "setup_wizard_completed"  # app_state row parlarr.api.auth keeps
SCHEMA_VERSION = 1
TIMEOUT_S = 10.0
MAX_RESPONSE_BYTES = 4096  # the collector answers 204; any body is ignored
FIRST_PING_MINUTES = 5  # after the first start-up and after setup; then daily with jitter
INTERVAL_MINUTES = 24 * 60
JITTER_MINUTES = 60
_OS = {"linux": "linux", "darwin": "darwin", "windows": "windows"}
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


class UsageState(CamelModel):
    install_id: str | None = None  # random UUIDv4, created before the first ping
    last_ping_day: date | None = None  # UTC day of the last ping the collector accepted


class UsageResult(CamelModel):
    sent: bool


def ping_body(install_id: str) -> dict[str, object]:
    """The whole request body (well under the collector's 1 KiB limit)."""
    return {
        "schema": SCHEMA_VERSION,
        "installId": install_id,
        "version": __version__,
        "os": _OS.get(platform.system().lower(), "other"),
        "arch": _ARCH.get(platform.machine().lower(), "other"),
        "docker": config.in_official_image(),
    }


def enabled() -> bool:
    if config.anonymous_usage_forced_off():
        return False
    return get_service().get_cached(GeneralSettings).anonymous_usage


async def _setup_finished() -> bool:
    async with session_scope() as session:
        row = await session.get(AppState, SETUP_KEY)
    return row is not None and row.value == "true"


async def ping_soon() -> None:
    """Called when the setup wizard finishes: bring the next run forward to FIRST_PING_MINUTES
    from now, so an installation is counted the day it is set up rather than a day later."""
    soon = payloads.now() + timedelta(minutes=FIRST_PING_MINUTES)
    async with session_scope() as session:
        row = await session.get(ScheduledTask, TASK_NAME)
        if row is not None and (row.next_run_at is None or row.next_run_at > soon):
            row.next_run_at = soon


async def load_state() -> UsageState:
    async with session_scope() as session:
        row = await session.get(AppState, STATE_KEY)
    if row is None:
        return UsageState()
    try:
        return UsageState.model_validate_json(row.value)
    except ValidationError:
        return UsageState()


async def _save_state(state: UsageState) -> None:
    value = state.model_dump_json(by_alias=True)
    async with session_scope() as session:
        row = await session.get(AppState, STATE_KEY)
        if row is None:
            session.add(AppState(key=STATE_KEY, value=value))
        else:
            row.value = value


async def _send(body: dict[str, object]) -> bool:
    """POST the body; True when the collector accepted it (2xx). Failures are logged at debug
    level only: the ping is not worth a warning, and the next scheduled run tries again."""
    client = http.create_client(
        http.OutboundPolicy(),
        timeout=TIMEOUT_S,
        headers={"User-Agent": f"{APP_NAME}/{__version__}"},
        max_response_bytes=MAX_RESPONSE_BYTES,
    )
    try:
        async with client:
            response = await client.post(config.usage_url(), json=body)
    except httpx2.HTTPError as exc:  # network, blocked destination, oversized answer
        log.debug("usage ping not sent: %s", type(exc).__name__)
        return False
    if not response.is_success:
        log.debug("usage ping refused with HTTP %d", response.status_code)
        return False
    return True


async def run(ctx: JobContext) -> UsageResult:
    """One ping per UTC day at most. Skipped (no request, no install ID) while turned off, before
    the setup wizard is finished, or once today's ping was accepted. A failed ping still
    completes the job, so it is never retried in a loop."""
    if not enabled() or not await _setup_finished():
        return UsageResult(sent=False)
    state = await load_state()
    today = payloads.now().astimezone(UTC).date()
    if state.last_ping_day == today:
        return UsageResult(sent=False)
    if state.install_id is None:
        state.install_id = str(uuid.uuid4())
        await _save_state(state)
    await ctx.checkpoint()  # a cancel or shutdown before the request sends nothing
    if not await _send(ping_body(state.install_id)):
        return UsageResult(sent=False)
    state.last_ping_day = today
    await _save_state(state)
    return UsageResult(sent=True)

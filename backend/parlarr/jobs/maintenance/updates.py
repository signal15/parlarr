"""Task ``update_check``: the latest GitHub Release of signal15/parlarr against ``__version__``
(spec section 12, SEC-63).

Only release metadata is read, through ``core.http``; nothing is downloaded or run. The result is
kept in ``app_state`` under ``update_check`` and served by ``GET /api/v1/system/updates``.
"""

import re
from datetime import datetime

import httpx2
from pydantic import BaseModel, ValidationError

from parlarr import APP_NAME, __version__
from parlarr.core import http
from parlarr.core.errors import UpstreamError
from parlarr.core.models import CamelModel
from parlarr.db.models.core import AppState
from parlarr.db.session import session_scope
from parlarr.jobs import payloads
from parlarr.jobs.context import JobContext
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.service import get_service

REPO = "signal15/parlarr"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
STATE_KEY = "update_check"
TIMEOUT_S = 15.0
MAX_RESPONSE_BYTES = 1024**2
FIRST_CHECK_MINUTES = 5  # after the first start-up; then every interval (24 h by default)

_SEMVER = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?")
# A release sorts after every pre-release of the same version.
_RELEASE = ((2, 0, ""),)

type SemverKey = tuple[int, int, int, tuple[tuple[int, int, str], ...]]


def semver_key(version: str) -> SemverKey | None:
    """Sort key with SemVer 2.0 precedence (build metadata ignored); None if not SemVer."""
    match = _SEMVER.fullmatch(version.strip())
    if match is None:
        return None
    major, minor, patch, pre = match.groups()
    identifiers: tuple[tuple[int, int, str], ...] = _RELEASE
    if pre is not None:
        # Numeric identifiers sort numerically and before alphanumeric ones.
        identifiers = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return int(major), int(minor), int(patch), identifiers


def is_newer(candidate: str | None, current: str = __version__) -> bool:
    new, old = semver_key(candidate or ""), semver_key(current)
    return new is not None and old is not None and new > old


def changelog_url(tag: str) -> str:
    """What changed between the running version and the release."""
    return f"https://github.com/{REPO}/compare/v{__version__}...{tag}"


class UpdateState(CamelModel):
    """The last successful check (``checked_at``; no latest version = no published release) and
    the last attempt, whose error stays until a check succeeds."""

    latest_version: str | None = None
    release_url: str | None = None
    changelog_url: str | None = None
    published_at: datetime | None = None
    checked_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_error: str | None = None


class PermanentUpstreamError(UpstreamError):
    """A GitHub answer that a retry would only repeat: a 4xx other than 429 (or a rate-limit
    403) and an unexpected body. The job fails at once; the next scheduled check tries again."""

    retryable = False


class UpdateResult(CamelModel):
    checked: bool
    latest_version: str | None = None
    update_available: bool = False


class _Release(BaseModel):
    """The fields of a GitHub release that are used (GitHub sends snake_case)."""

    tag_name: str
    html_url: str
    published_at: datetime | None = None


async def load_state() -> UpdateState:
    async with session_scope() as session:
        row = await session.get(AppState, STATE_KEY)
    if row is None:
        return UpdateState()
    try:
        return UpdateState.model_validate_json(row.value)
    except ValidationError:
        return UpdateState()


async def _save_state(state: UpdateState) -> None:
    value = state.model_dump_json(by_alias=True)
    async with session_scope() as session:
        row = await session.get(AppState, STATE_KEY)
        if row is None:
            session.add(AppState(key=STATE_KEY, value=value))
        else:
            row.value = value


async def _fetch_release() -> _Release | None:
    """The latest release (drafts and pre-releases excluded); ``None`` when none is published."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{APP_NAME}/{__version__}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    client = http.create_client(
        http.OutboundPolicy(),
        timeout=TIMEOUT_S,
        headers=headers,
        max_response_bytes=MAX_RESPONSE_BYTES,
    )
    try:
        async with client:
            response = await client.get(LATEST_URL)
    except http.ResponseTooLargeError as exc:
        raise PermanentUpstreamError("GitHub sent an unexpected release response") from exc
    except httpx2.TransportError as exc:
        raise UpstreamError(f"cannot reach GitHub: {type(exc).__name__}") from exc
    except httpx2.HTTPError as exc:  # a corrupt encoded body, too many redirects
        raise PermanentUpstreamError("GitHub sent an unexpected release response") from exc
    status = response.status_code
    if status == 404:  # no published release yet
        return None
    # GitHub signals its rate limit with 429, or with 403 and no requests remaining.
    rate_limited = status == 403 and response.headers.get("x-ratelimit-remaining") == "0"
    if status == 429 or status >= 500 or rate_limited:
        raise UpstreamError(f"GitHub answered {status} to the release check")
    if status != 200:
        raise PermanentUpstreamError(f"GitHub answered {status} to the release check")
    try:
        return _Release.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise PermanentUpstreamError("GitHub sent an unexpected release response") from exc


async def check() -> UpdateState:
    """Ask GitHub for the latest release and store it. A failure keeps the last successful
    result, stores the error with the attempt time and is raised (retryable or not)."""
    attempt = payloads.now()
    try:
        release = await _fetch_release()
    except UpstreamError as exc:
        failed = await load_state()
        failed.last_attempt_at, failed.last_error = attempt, exc.message
        await _save_state(failed)
        raise
    state = UpdateState(checked_at=attempt, last_attempt_at=attempt)
    if release is not None:
        state.latest_version = release.tag_name.removeprefix("v")
        state.release_url = release.html_url
        state.changelog_url = changelog_url(release.tag_name)
        state.published_at = release.published_at
    await _save_state(state)
    return state


async def run(ctx: JobContext) -> UpdateResult:
    """Skipped (no request) while ``general.update_check`` is off."""
    if not get_service().get_cached(GeneralSettings).update_check:
        return UpdateResult(checked=False)
    state = await check()
    return UpdateResult(
        checked=True,
        latest_version=state.latest_version,
        update_available=is_newer(state.latest_version),
    )

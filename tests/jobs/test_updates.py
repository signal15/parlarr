"""Task ``update_check`` against a mocked GitHub Releases API (PR-15 acceptance 5, SEC-63)."""

from collections.abc import Callable
from datetime import timedelta
from functools import partial
from typing import Any

import httpx2
import pytest

from parlarr import __version__
from parlarr.core import http
from parlarr.core.errors import UpstreamError
from parlarr.db.models.jobs import ScheduledTask
from parlarr.db.session import session_scope
from parlarr.jobs import maintenance, queue, scheduler
from parlarr.jobs.maintenance import updates
from parlarr.jobs.payloads import JobType, RequestedBy, TaskPayload
from tests.plugins.jobs import (
    Clock,
    JobRunner,
    job_row,
    put_settings,
    wait_status,
    wait_until,
)

pytestmark = pytest.mark.anyio

RELEASE = {
    "tag_name": "v9.1.0",
    "html_url": "https://github.com/signal15/parlarr/releases/tag/v9.1.0",
    "published_at": "2026-03-01T09:30:00Z",
    "body": "release notes are never stored",
}

type Responder = Callable[[httpx2.Request], httpx2.Response]


def fake_github(monkeypatch: pytest.MonkeyPatch, responder: Responder) -> list[httpx2.Request]:
    """core.http.create_client answers from ``responder``; returns the requests seen, after
    asserting the client is built with a policy and a timeout."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return responder(request)

    def create_client(policy: http.OutboundPolicy, **kwargs: Any) -> httpx2.AsyncClient:
        assert isinstance(policy, http.OutboundPolicy) and kwargs["timeout"] > 0
        return httpx2.AsyncClient(
            transport=httpx2.MockTransport(handler), headers=kwargs.get("headers")
        )

    monkeypatch.setattr(http, "create_client", create_client)
    return seen


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Callable[[Responder], list[httpx2.Request]]:
    return partial(fake_github, monkeypatch)


@pytest.mark.parametrize(
    ("candidate", "current", "newer"),
    [
        ("1.0.1", "1.0.0", True),
        ("v1.10.0", "1.9.9", True),
        ("2.0.0", "10.0.0", False),
        ("1.0.0", "1.0.0", False),
        ("1.0.0", "1.0.0-rc.1", True),  # a release follows its pre-releases
        ("1.0.0-rc.2", "1.0.0-rc.10", False),  # numeric identifiers compare as numbers
        ("1.0.0-beta", "1.0.0-alpha.1", True),
        ("1.0.0-alpha.1", "1.0.0-alpha", True),  # more identifiers win when the rest is equal
        ("1.0.0-alpha.beta", "1.0.0-alpha.1", True),  # alphanumeric after numeric
        ("1.0.0+build.7", "1.0.0", False),  # build metadata is ignored
        ("not-a-version", "1.0.0", False),
        (None, "1.0.0", False),
        ("1.2.3", "dev", False),
    ],
)
def test_semver_precedence(candidate: str | None, current: str, newer: bool) -> None:
    assert updates.is_newer(candidate, current) is newer


async def test_update_check_reports_a_newer_release_with_its_changelog(
    job_runner: JobRunner, clock: Clock, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    """Acceptance 5 through the task, as the scheduler runs it."""
    seen = github(lambda request: httpx2.Response(200, json=RELEASE))
    maintenance.register()
    ref = await queue.enqueue(
        JobType.UPDATE_CHECK, TaskPayload(), title="Check", requested_by=RequestedBy.SCHEDULE
    )
    job = await wait_status(ref.id, "completed", "failed")
    assert job.status == "completed", job.error_message
    assert job.result == {"checked": True, "latest_version": "9.1.0", "update_available": True}
    assert [str(r.url) for r in seen] == [updates.LATEST_URL]
    assert seen[0].headers["accept"] == "application/vnd.github+json"
    state = await updates.load_state()
    assert state.latest_version == "9.1.0" and state.checked_at == clock.now
    assert state.release_url == RELEASE["html_url"]
    assert state.changelog_url == (
        f"https://github.com/signal15/parlarr/compare/v{__version__}...v9.1.0"
    )


async def test_update_check_is_skipped_when_disabled(
    job_runner: JobRunner, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    seen = github(lambda request: httpx2.Response(200, json=RELEASE))
    await put_settings("general", updateCheck=False)
    maintenance.register()
    ref = await queue.enqueue(
        JobType.UPDATE_CHECK, TaskPayload(manual=True), title="Check", requested_by=RequestedBy.UI
    )
    job = await wait_status(ref.id, "completed", "failed")
    assert job.result == {"checked": False, "latest_version": None, "update_available": False}
    assert seen == []  # no request at all
    assert (await updates.load_state()).checked_at is None


def _raise(exc: Exception) -> Responder:
    def responder(request: httpx2.Request) -> httpx2.Response:
        raise exc

    return responder


async def test_no_published_release_is_a_successful_check(
    job_db: None, clock: Clock, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    github(lambda request: httpx2.Response(404, json={"message": "Not Found"}))
    state = await updates.check()
    assert state.latest_version is None and state.checked_at == clock.now
    assert (state.last_attempt_at, state.last_error) == (clock.now, None)


@pytest.mark.parametrize(
    ("responder", "retryable", "message"),
    [
        (lambda r: httpx2.Response(500), True, "GitHub answered 500 to the release check"),
        (lambda r: httpx2.Response(503), True, "GitHub answered 503 to the release check"),
        (lambda r: httpx2.Response(429), True, "GitHub answered 429 to the release check"),
        (
            lambda r: httpx2.Response(403, headers={"X-RateLimit-Remaining": "0"}),
            True,
            "GitHub answered 403 to the release check",
        ),
        (_raise(httpx2.ConnectError("refused")), True, "cannot reach GitHub: ConnectError"),
        (_raise(httpx2.ReadTimeout("slow")), True, "cannot reach GitHub: ReadTimeout"),
        (lambda r: httpx2.Response(403), False, "GitHub answered 403 to the release check"),
        (lambda r: httpx2.Response(401), False, "GitHub answered 401 to the release check"),
        (lambda r: httpx2.Response(451), False, "GitHub answered 451 to the release check"),
        (lambda r: httpx2.Response(301), False, "GitHub answered 301 to the release check"),
        (
            lambda r: httpx2.Response(200, json={"unexpected": True}),
            False,
            "GitHub sent an unexpected release response",
        ),
        (
            lambda r: httpx2.Response(200, content=b"<html>"),
            False,
            "GitHub sent an unexpected release response",
        ),
        (
            lambda r: httpx2.Response(
                200, headers={"Content-Encoding": "gzip"}, content=b"not gzip data"
            ),
            False,
            "GitHub sent an unexpected release response",
        ),
        (
            _raise(httpx2.TooManyRedirects("loop")),
            False,
            "GitHub sent an unexpected release response",
        ),
        (
            _raise(http.ResponseTooLargeError("too big")),
            False,
            "GitHub sent an unexpected release response",
        ),
    ],
)
async def test_failed_check_is_stored_and_classified(
    job_db: None,
    clock: Clock,
    github: Callable[[Responder], list[httpx2.Request]],
    responder: Responder,
    retryable: bool,
    message: str,
) -> None:
    """Issue #122: a failure keeps the last good result and stores the error with the attempt
    time; 429, a rate-limit 403, 5xx and network errors are retried, other answers are not."""
    github(lambda request: httpx2.Response(200, json=RELEASE))
    good = await updates.check()
    clock.advance(3600)
    github(responder)
    with pytest.raises(UpstreamError) as raised:
        await updates.check()
    assert (raised.value.message, raised.value.retryable) == (message, retryable)
    state = await updates.load_state()
    assert (state.last_error, state.last_attempt_at) == (message, clock.now)
    assert state.checked_at == good.checked_at and state.latest_version == "9.1.0"
    github(lambda request: httpx2.Response(200, json=RELEASE))
    recovered = await updates.check()
    assert (recovered.last_error, recovered.checked_at) == (None, clock.now)


async def test_permanent_failure_fails_the_job_without_retry(
    job_runner: JobRunner, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    seen = github(lambda request: httpx2.Response(403, json={"message": "Forbidden"}))
    maintenance.register()
    ref = await queue.enqueue(
        JobType.UPDATE_CHECK, TaskPayload(manual=True), title="Check", requested_by=RequestedBy.UI
    )
    job = await wait_status(ref.id, "failed")
    assert (job.attempt, job.error_code) == (0, "upstream_error") and len(seen) == 1
    assert job.error_message == "GitHub answered 403 to the release check"


async def test_server_error_is_retried(
    job_runner: JobRunner, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    seen = github(lambda request: httpx2.Response(502))
    maintenance.register()
    ref = await queue.enqueue(
        JobType.UPDATE_CHECK, TaskPayload(), title="Check", requested_by=RequestedBy.SCHEDULE
    )

    async def attempted() -> bool:
        return (await job_row(ref.id)).attempt >= 1

    await wait_until(attempted)
    job = await job_row(ref.id)
    assert (job.status, job.attempt, len(seen)) == ("queued", 1, 1)
    assert job.not_before is not None


async def test_first_check_runs_minutes_after_the_first_start_up(
    job_db: None, clock: Clock
) -> None:
    """Issue #122: the first scheduled check is not a day after installation."""
    maintenance.register()
    await scheduler.ensure_rows()
    async with session_scope() as session:
        row = await session.get(ScheduledTask, "update_check")
        backup = await session.get(ScheduledTask, "backup")
    assert row is not None and backup is not None
    assert row.next_run_at == clock.now + timedelta(minutes=updates.FIRST_CHECK_MINUTES)
    assert row.interval_minutes == 24 * 60
    assert backup.next_run_at == clock.now + timedelta(minutes=backup.interval_minutes)

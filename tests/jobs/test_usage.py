"""Task ``usage_ping`` (brief D22, issue #97) against a fake collector: the exact body, one
accepted ping per UTC day, the off switches, quiet failures and the schedule."""

import json
import logging
import uuid
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from typing import Any

import httpx2
import pytest

from parlarr import __version__
from parlarr.api import auth
from parlarr.core import http
from parlarr.db.models.core import AppState
from parlarr.db.models.jobs import ScheduledTask
from parlarr.db.session import session_scope
from parlarr.jobs import maintenance, queue, scheduler
from parlarr.jobs.maintenance import usage
from parlarr.jobs.payloads import JobType, RequestedBy, TaskPayload
from tests.plugins.jobs import Clock, JobRunner, put_settings, wait_status

pytestmark = pytest.mark.anyio

type Responder = Callable[[httpx2.Request], httpx2.Response]
type Collector = Callable[[Responder], list[httpx2.Request]]


def accept(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(204)


def fake_collector(monkeypatch: pytest.MonkeyPatch, responder: Responder) -> list[httpx2.Request]:
    """core.http.create_client answers from ``responder``; returns the requests seen, after
    asserting the client is built with a policy, the 10 s timeout and the response cap."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return responder(request)

    def create_client(policy: http.OutboundPolicy, **kwargs: Any) -> httpx2.AsyncClient:
        assert isinstance(policy, http.OutboundPolicy)
        assert kwargs["timeout"] == usage.TIMEOUT_S == 10.0
        assert kwargs["max_response_bytes"] == usage.MAX_RESPONSE_BYTES
        return httpx2.AsyncClient(
            transport=httpx2.MockTransport(handler), headers=kwargs.get("headers")
        )

    monkeypatch.setattr(http, "create_client", create_client)
    return seen


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Collector:
    return partial(fake_collector, monkeypatch)


async def ping(*, setup_finished: bool = True) -> dict[str, Any] | None:
    """Run the task as the scheduler does; the job always completes. The setup wizard is marked
    finished first unless ``setup_finished`` is False."""
    if setup_finished:
        await auth.set_app_state(usage.SETUP_KEY, "true")
    maintenance.register()
    ref = await queue.enqueue(
        JobType.USAGE_PING, TaskPayload(), title="Ping", requested_by=RequestedBy.SCHEDULE
    )
    job = await wait_status(ref.id, "completed", "failed")
    assert (job.status, job.attempt) == ("completed", 0), job.error_message
    return job.result


async def test_the_ping_body_is_exactly_the_contract(
    job_runner: JobRunner, clock: Clock, collector: Collector, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PARLARR_USAGE_URL")  # the collector itself (the fake transport answers)
    monkeypatch.setattr(usage.platform, "system", lambda: "Linux")
    monkeypatch.setattr(usage.platform, "machine", lambda: "x86_64")
    seen = collector(accept)
    assert await ping() == {"sent": True}
    [request] = seen
    assert (request.method, str(request.url)) == ("POST", "https://usage.parlarr.app/v1/ping")
    assert request.headers["content-type"] == "application/json"
    assert request.headers["user-agent"] == f"Parlarr/{__version__}"
    assert not {"authorization", "cookie", "x-api-key"} & set(request.headers.keys())
    assert len(request.content) <= 1024
    body = json.loads(request.content)
    install_id = body["installId"]
    assert uuid.UUID(install_id).version == 4
    assert body == {
        "schema": 1,
        "installId": install_id,
        "version": __version__,
        "os": "linux",
        "arch": "amd64",
        "docker": False,
    }
    state = await usage.load_state()
    assert (state.install_id, state.last_ping_day) == (install_id, clock.now.date())


@pytest.mark.parametrize(
    ("system", "machine", "os_name", "arch"),
    [
        ("Linux", "aarch64", "linux", "arm64"),
        ("Darwin", "arm64", "darwin", "arm64"),
        ("Windows", "AMD64", "windows", "amd64"),
        ("FreeBSD", "riscv64", "other", "other"),
        ("", "", "other", "other"),
    ],
)
def test_os_and_arch_are_normalised(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, os_name: str, arch: str
) -> None:
    monkeypatch.setattr(usage.platform, "system", lambda: system)
    monkeypatch.setattr(usage.platform, "machine", lambda: machine)
    body = usage.ping_body("id")
    assert (body["os"], body["arch"]) == (os_name, arch)


def test_docker_is_true_only_in_the_official_image(monkeypatch: pytest.MonkeyPatch) -> None:
    assert usage.ping_body("id")["docker"] is False
    monkeypatch.setenv("PARLARR_CONTAINER", "1")  # docker/Dockerfile sets it
    assert usage.ping_body("id")["docker"] is True


async def test_one_accepted_ping_per_utc_day_with_the_same_install_id(
    job_runner: JobRunner, clock: Clock, collector: Collector
) -> None:
    seen = collector(accept)
    assert await ping() == {"sent": True}  # 2026-03-10 12:00 UTC
    assert await ping() == {"sent": False}  # same day: no request
    clock.advance(11.5 * 3600)  # 23:30 UTC, already the next day in Paris: still the same UTC day
    assert await ping() == {"sent": False}
    clock.advance(3600)  # 00:30 UTC on 2026-03-11
    assert await ping() == {"sent": True}
    assert len(seen) == 2
    ids = {json.loads(request.content)["installId"] for request in seen}
    assert len(ids) == 1 and (await usage.load_state()).install_id in ids


async def test_the_endpoint_can_be_overridden(
    job_runner: JobRunner, collector: Collector, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARLARR_USAGE_URL", "http://collector.test:8787/v1/ping")
    seen = collector(accept)
    await ping()
    assert [str(r.url) for r in seen] == ["http://collector.test:8787/v1/ping"]


@pytest.mark.parametrize("switch", ["setting", "environment"])
async def test_turned_off_sends_nothing_and_creates_no_install_id(
    job_runner: JobRunner, collector: Collector, monkeypatch: pytest.MonkeyPatch, switch: str
) -> None:
    seen = collector(accept)
    if switch == "setting":
        await put_settings("general", anonymousUsage=False)
    else:  # wins over the setting, which stays on
        monkeypatch.setenv("PARLARR_ANONYMOUS_USAGE", "false")
    assert await ping() == {"sent": False}
    assert seen == []
    async with session_scope() as session:
        assert await session.get(AppState, usage.STATE_KEY) is None


async def test_nothing_is_sent_and_no_install_id_is_created_before_setup_is_finished(
    job_runner: JobRunner, collector: Collector
) -> None:
    """The switch and the list of what is sent are in the setup wizard's last step."""
    seen = collector(accept)
    assert await ping(setup_finished=False) == {"sent": False}
    await auth.set_app_state(usage.SETUP_KEY, "false")  # what parlarr.api.auth writes on first run
    assert await ping(setup_finished=False) == {"sent": False}
    assert seen == []
    async with session_scope() as session:
        assert await session.get(AppState, usage.STATE_KEY) is None
    assert await ping() == {"sent": True}
    assert len(seen) == 1


async def test_finishing_setup_brings_a_later_run_forward(job_db: None, clock: Clock) -> None:
    maintenance.register()
    await scheduler.ensure_rows()
    soon = clock.now + timedelta(minutes=5)
    async with session_scope() as session:
        row = await session.get(ScheduledTask, usage.TASK_NAME)
        assert row is not None and row.next_run_at == soon
        row.next_run_at = clock.now + timedelta(minutes=1)
    await usage.ping_soon()  # an earlier run stays
    async with session_scope() as session:
        row = await session.get(ScheduledTask, usage.TASK_NAME)
        assert row is not None and row.next_run_at == clock.now + timedelta(minutes=1)
        row.next_run_at = clock.now + timedelta(hours=20)
    await usage.ping_soon()
    async with session_scope() as session:
        row = await session.get(ScheduledTask, usage.TASK_NAME)
        assert row is not None and row.next_run_at == soon


def _raise(exc: Exception) -> Responder:
    def responder(request: httpx2.Request) -> httpx2.Response:
        raise exc

    return responder


@pytest.mark.parametrize(
    "responder",
    [
        lambda r: httpx2.Response(400),
        lambda r: httpx2.Response(405),
        lambda r: httpx2.Response(413),
        lambda r: httpx2.Response(500, text="collector down"),
        lambda r: httpx2.Response(301, headers={"Location": "https://elsewhere.test/"}),
        _raise(httpx2.ConnectError("refused")),
        _raise(httpx2.ReadTimeout("slow")),
        _raise(http.ResponseTooLargeError("too big")),
        _raise(http.BlockedDestinationError("blocked")),
    ],
)
async def test_a_failed_ping_is_logged_at_debug_and_waits_for_the_next_run(
    job_runner: JobRunner,
    collector: Collector,
    caplog: pytest.LogCaptureFixture,
    responder: Responder,
) -> None:
    """The job still completes (no retry loop) and nothing above debug is logged; the next run
    the same day tries again because no ping was accepted yet."""
    collector(responder)
    with caplog.at_level(logging.DEBUG, logger=usage.__name__):
        assert await ping() == {"sent": False}
    records = [r for r in caplog.records if r.name == usage.__name__]
    assert records and {r.levelno for r in records} == {logging.DEBUG}
    assert (await usage.load_state()).last_ping_day is None
    seen = collector(accept)
    assert await ping() == {"sent": True}
    assert len(seen) == 1


async def test_a_response_body_is_ignored(job_runner: JobRunner, collector: Collector) -> None:
    collector(lambda r: httpx2.Response(200, json={"anything": "ignored"}))
    assert await ping() == {"sent": True}


async def test_first_ping_minutes_after_the_first_start_up_then_daily_with_jitter(
    job_db: None, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first ping is not a day after installation; every later one is 24 h plus up to an
    hour of random jitter after the last, and the other tasks get no jitter."""
    maintenance.register()
    await scheduler.ensure_rows()

    async def row(name: str) -> ScheduledTask:
        async with session_scope() as session:
            found = await session.get(ScheduledTask, name)
        assert found is not None
        return found

    first = await row("usage_ping")
    assert first.next_run_at == clock.now + timedelta(minutes=5)
    assert (first.interval_minutes, first.enabled) == (24 * 60, True)
    bounds: list[int] = []
    monkeypatch.setattr(scheduler.secrets, "randbelow", lambda n: bounds.append(n) or n - 1)
    clock.advance(5 * 60)
    await scheduler.tick()  # usage_ping and update_check are due
    assert (await row("usage_ping")).next_run_at == clock.now + timedelta(hours=25)
    assert (await row("update_check")).next_run_at == clock.now + timedelta(hours=24)
    assert sorted(bounds) == [1, 3601]
    monkeypatch.setattr(scheduler.secrets, "randbelow", lambda n: 0)
    await scheduler.run_task_now("usage_ping")
    assert (await row("usage_ping")).next_run_at == clock.now + timedelta(hours=24)

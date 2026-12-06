"""The anonymous usage ping over HTTP (brief D22, issue #97): the ``general.anonymousUsage``
setting, its read-only schema under PARLARR_ANONYMOUS_USAGE=false, and System → Tasks → Run now."""

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr import __version__
from parlarr.db.models.jobs import ScheduledTask
from parlarr.db.session import session_scope
from parlarr.jobs import payloads
from tests.jobs.test_usage import Collector, accept, fake_collector
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import wait_status

pytestmark = pytest.mark.anyio


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Collector:
    return lambda responder: fake_collector(monkeypatch, responder)


@pytest.fixture
def forced_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The variable is set before the app starts, as in a container's environment."""
    monkeypatch.setenv("PARLARR_ANONYMOUS_USAGE", "false")


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def usage_field(client: httpx2.AsyncClient) -> dict[str, Any]:
    schema = (await client.get("/api/v1/settings/schema")).json()
    general = next(s for s in schema["sections"] if s["name"] == "general")
    field: dict[str, Any] = general["schema"]["properties"]["anonymousUsage"]
    return field


async def finish_setup(client: httpx2.AsyncClient) -> None:
    assert (await client.post("/api/v1/setup/complete")).status_code == 200


async def run_now(client: httpx2.AsyncClient) -> dict[str, Any]:
    response = await client.post("/api/v1/system/tasks/usage_ping/run")
    assert response.status_code == 200, response.text
    job = await wait_status(response.json()["id"], "completed", "failed")
    assert job.status == "completed", job.error_message
    assert job.result is not None
    return job.result


async def test_run_now_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.post("/api/v1/system/tasks/usage_ping/run")
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_setting_is_on_by_default_and_turns_the_ping_off(
    client: httpx2.AsyncClient, collector: Collector
) -> None:
    general = (await client.get("/api/v1/settings/general")).json()
    assert general["anonymousUsage"] is True
    field = await usage_field(client)
    assert field["default"] is True and field["x-widget"] == "anonymous-usage"
    assert "readOnly" not in field
    seen = collector(accept)
    assert await run_now(client) == {"sent": False}  # the setup wizard is not finished yet
    assert seen == []
    await finish_setup(client)
    assert await run_now(client) == {"sent": True}
    [request] = seen
    assert json.loads(request.content)["version"] == __version__
    saved = await client.put("/api/v1/settings/general", json=general | {"anonymousUsage": False})
    assert saved.status_code == 200 and saved.json()["anonymousUsage"] is False
    assert await run_now(client) == {"sent": False}
    assert len(seen) == 1


async def test_environment_turns_it_off_and_marks_the_setting_read_only(
    forced_off: None, client: httpx2.AsyncClient, collector: Collector
) -> None:
    field = await usage_field(client)
    assert field["readOnly"] is True
    general = (await client.get("/api/v1/settings/general")).json()
    assert general["anonymousUsage"] is True  # the stored value; the variable wins at run time
    await finish_setup(client)
    seen = collector(accept)
    assert await run_now(client) == {"sent": False}
    assert seen == []


async def test_finishing_setup_brings_the_next_ping_forward(client: httpx2.AsyncClient) -> None:
    """The runs before setup was finished sent nothing, so the next one is a few minutes after
    the wizard's last step rather than up to a day later."""

    async def next_run() -> Any:
        async with session_scope() as session:
            row = await session.get(ScheduledTask, "usage_ping")
            assert row is not None
            return row.next_run_at

    async with session_scope() as session:
        row = await session.get(ScheduledTask, "usage_ping")
        assert row is not None
        row.next_run_at = payloads.now() + timedelta(hours=20)
    await finish_setup(client)
    soon = payloads.now() + timedelta(minutes=5)
    assert soon - timedelta(minutes=1) < await next_run() <= soon

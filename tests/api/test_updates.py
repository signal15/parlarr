"""``GET /api/v1/system/updates`` and "Check now" (PR-15 acceptance 5)."""

from collections.abc import AsyncIterator, Callable
from functools import partial

import httpx2
import pytest
from fastapi import FastAPI

from parlarr import __version__
from tests.jobs.test_updates import RELEASE, Responder, fake_github
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import wait_status

pytestmark = pytest.mark.anyio


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> Callable[[Responder], list[httpx2.Request]]:
    return partial(fake_github, monkeypatch)


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def test_updates_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.get("/api/v1/system/updates")
    assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_check_now_reports_a_newer_release_and_links_to_its_changelog(
    client: httpx2.AsyncClient, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    before = (await client.get("/api/v1/system/updates")).json()
    assert before == {
        "currentVersion": __version__,
        "latestVersion": None,
        "updateAvailable": False,
        "releaseUrl": "https://github.com/signal15/parlarr/releases",
        "changelogUrl": None,
        "publishedAt": None,
        "checkedAt": None,
        "lastAttemptAt": None,
        "lastError": None,
    }
    seen = github(lambda request: httpx2.Response(200, json=RELEASE))
    ref = (await client.post("/api/v1/system/tasks/update_check/run")).json()
    assert (await wait_status(ref["id"], "completed", "failed")).status == "completed"
    after = (await client.get("/api/v1/system/updates")).json()
    assert len(seen) == 1
    assert after["latestVersion"] == "9.1.0" and after["updateAvailable"] is True
    assert after["releaseUrl"] == RELEASE["html_url"]
    assert after["changelogUrl"].endswith(f"/compare/v{__version__}...v9.1.0")
    assert after["publishedAt"] == "2026-03-01T09:30:00Z" and after["checkedAt"].endswith("Z")
    assert "body" not in after and "release notes" not in str(after)


async def test_without_a_release_the_link_is_the_releases_page(
    client: httpx2.AsyncClient, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    """GitHub answers 404 before the first release: the page still links every changelog."""
    github(lambda request: httpx2.Response(404, json={"message": "Not Found"}))
    ref = (await client.post("/api/v1/system/tasks/update_check/run")).json()
    assert (await wait_status(ref["id"], "completed", "failed")).status == "completed"
    after = (await client.get("/api/v1/system/updates")).json()
    assert (after["latestVersion"], after["updateAvailable"]) == (None, False)
    assert after["checkedAt"] is not None and after["changelogUrl"] is None
    assert after["releaseUrl"] == "https://github.com/signal15/parlarr/releases"


async def test_an_older_release_is_not_an_update(
    client: httpx2.AsyncClient, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    github(lambda request: httpx2.Response(200, json={**RELEASE, "tag_name": "v0.0.1"}))
    ref = (await client.post("/api/v1/system/tasks/update_check/run")).json()
    await wait_status(ref["id"], "completed")
    after = (await client.get("/api/v1/system/updates")).json()
    assert (after["latestVersion"], after["updateAvailable"]) == ("0.0.1", False)


async def test_a_failed_check_is_visible_and_keeps_the_last_result(
    client: httpx2.AsyncClient, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    """Issue #122: GET /system/updates reports the failure and when it happened; the result of
    the last successful check stays."""
    github(lambda request: httpx2.Response(200, json=RELEASE))
    ref = (await client.post("/api/v1/system/tasks/update_check/run")).json()
    await wait_status(ref["id"], "completed")
    good = (await client.get("/api/v1/system/updates")).json()
    github(lambda request: httpx2.Response(403, json={"message": "Forbidden"}))
    ref = (await client.post("/api/v1/system/tasks/update_check/run")).json()
    assert (await wait_status(ref["id"], "completed", "failed")).status == "failed"  # no retry
    after = (await client.get("/api/v1/system/updates")).json()
    assert after["lastError"] == "GitHub answered 403 to the release check"
    assert after["lastAttemptAt"].endswith("Z") and after["lastAttemptAt"] >= good["checkedAt"]
    assert (after["latestVersion"], after["checkedAt"]) == ("9.1.0", good["checkedAt"])


async def test_no_release_published(
    client: httpx2.AsyncClient, github: Callable[[Responder], list[httpx2.Request]]
) -> None:
    github(lambda request: httpx2.Response(404, json={"message": "Not Found"}))
    ref = (await client.post("/api/v1/system/tasks/update_check/run")).json()
    await wait_status(ref["id"], "completed")
    after = (await client.get("/api/v1/system/updates")).json()
    assert after["checkedAt"] is not None and after["latestVersion"] is None
    assert (after["updateAvailable"], after["lastError"]) == (False, None)

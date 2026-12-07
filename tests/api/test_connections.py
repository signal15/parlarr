"""Connect tab endpoints over HTTP (02-contracts.md section 13.1, PR-12) and the connection
health source (section 10)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from starlette.types import Receive, Scope, Send

from parlarr.api import testers
from parlarr.api.models import HealthCheck
from parlarr.api.routes import health
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.settings.sections import media_management
from tests.mocks import arr
from tests.mocks.arr_library import ArrLibrary, MediaSource
from tests.mocks.notify import GOTIFY_TOKEN, NotifyMock
from tests.mocks.server import serve
from tests.plugins.app import SetupDone, make_client
from tests.plugins.arr import RADARR_KEY, SONARR_KEY
from tests.plugins.jobs import wait_until

pytestmark = pytest.mark.anyio

WRONG = "e" * 32


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


async def create(
    client: httpx2.AsyncClient,
    url: str,
    *,
    kind: str = "sonarr",
    name: str = "Sonarr",
    key: str | None = SONARR_KEY,
    enabled: bool = True,
) -> dict:
    response = await client.post(
        "/api/v1/connections",
        json={
            "kind": kind,
            "name": name,
            "enabled": enabled,
            "config": {"baseUrl": url, "apiKey": key},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_connection_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in (
            ("GET", "/api/v1/connections/schema"),
            ("GET", "/api/v1/connections"),
            ("POST", "/api/v1/connections"),
            ("GET", "/api/v1/connections/1"),
            ("PUT", "/api/v1/connections/1"),
            ("DELETE", "/api/v1/connections/1"),
            ("POST", "/api/v1/connections/test"),
            ("POST", "/api/v1/connections/1/test"),
            ("GET", "/api/v1/connections/1/rootfolders"),
            ("GET", "/api/v1/connections/1/webhook"),
        ):
            body = {} if method in ("POST", "PUT") else None
            response = await anon.request(method, path, json=body)
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized"), path


async def test_schema_lists_kinds_with_secret_and_widget_hints(client: httpx2.AsyncClient) -> None:
    response = await client.get("/api/v1/connections/schema")
    assert response.status_code == 200
    kinds = {k["kind"]: k for k in response.json()}
    assert {"sonarr", "radarr"} <= set(kinds)  # PR-13 adds more kinds
    assert (kinds["sonarr"]["category"], kinds["sonarr"]["title"]) == ("library", "Sonarr")
    properties = kinds["sonarr"]["schema"]["properties"]
    assert properties["apiKey"]["x-secret"] is True
    assert properties["sourcePriorityOverride"]["x-widget"] == "source-priority"
    assert {"baseUrl", "syncEnabled", "rescanAfterWrite", "tagsFilter", "allowLinkLocal"} <= set(
        properties
    )


async def test_crud_keeps_secrets_write_only(client: httpx2.AsyncClient) -> None:
    created = await create(client, "http://sonarr.lan:8989")
    assert created["config"]["apiKey"] is None and created["config"]["apiKeySet"] is True
    assert created["category"] == "library" and SONARR_KEY not in str(created)
    one = (await client.get(f"/api/v1/connections/{created['id']}")).json()
    assert one == created
    listed = (await client.get("/api/v1/connections", params={"category": "library"})).json()
    assert [c["id"] for c in listed] == [created["id"]]
    assert (await client.get("/api/v1/connections", params={"kind": "radarr"})).json() == []
    url = f"/api/v1/connections/{created['id']}"

    kept = await client.put(
        url,
        json={"name": "Renamed", "enabled": False, "config": {"baseUrl": "http://sonarr.lan:8989"}},
    )
    assert kept.status_code == 200
    assert kept.json()["config"]["apiKeySet"] is True and kept.json()["name"] == "Renamed"
    moved = await client.put(
        url,
        json={"name": "Renamed", "enabled": True, "config": {"baseUrl": "http://attacker.test"}},
    )
    assert moved.status_code == 422
    assert moved.json()["details"][0]["loc"] == ["body", "config", "apiKey"]
    cleared = await client.put(
        url,
        json={
            "name": "Renamed",
            "enabled": True,
            "config": {"baseUrl": "http://sonarr.lan:8989", "apiKey": ""},
        },
    )
    assert cleared.json()["config"]["apiKeySet"] is False

    duplicate = await client.post(
        "/api/v1/connections",
        json={"kind": "sonarr", "name": "Renamed", "config": {"baseUrl": "http://x:1"}},
    )
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "conflict")
    bad = await client.post(
        "/api/v1/connections", json={"kind": "sonarr", "name": "Bad", "config": {"baseUrl": "nope"}}
    )
    assert bad.status_code == 422 and bad.json()["details"][0]["loc"] == [
        "body",
        "config",
        "baseUrl",
    ]
    unknown = await client.post(
        "/api/v1/connections", json={"kind": "kodi", "name": "K", "config": {}}
    )
    assert unknown.status_code == 422

    assert (await client.delete(url)).status_code == 204
    assert (await client.get(url)).status_code == 404
    assert (await client.delete(url)).status_code == 404


async def test_unsaved_test_merges_the_stored_key(
    client: httpx2.AsyncClient, sonarr_url: str, radarr_url: str
) -> None:
    ok = await client.post(
        "/api/v1/connections/test",
        json={"kind": "sonarr", "config": {"baseUrl": sonarr_url, "apiKey": SONARR_KEY}},
    )
    assert ok.status_code == 200 and ok.json()["ok"] is True
    assert ok.json()["message"] == "Sonarr 4.0.0.0"
    wrong = await client.post(
        "/api/v1/connections/test",
        json={"kind": "sonarr", "config": {"baseUrl": sonarr_url, "apiKey": WRONG}},
    )
    assert wrong.json() == {"ok": False, "message": "Sonarr rejected the API key", "details": {}}
    saved = await create(client, sonarr_url)
    merged = await client.post(
        "/api/v1/connections/test",
        json={"id": saved["id"], "kind": "sonarr", "config": {"baseUrl": sonarr_url}},
    )
    assert merged.json()["ok"] is True
    elsewhere = await client.post(
        "/api/v1/connections/test",
        json={"id": saved["id"], "kind": "sonarr", "config": {"baseUrl": radarr_url}},
    )
    assert elsewhere.status_code == 422  # the stored key never goes to a new address
    wrong_kind = await client.post(
        "/api/v1/connections/test",
        json={"id": saved["id"], "kind": "radarr", "config": {"baseUrl": radarr_url}},
    )
    assert wrong_kind.status_code == 400
    by_id = await client.post(f"/api/v1/connections/{saved['id']}/test")
    assert by_id.json()["ok"] is True


async def test_link_local_url_is_refused_unless_allowed(client: httpx2.AsyncClient) -> None:
    config = {"baseUrl": "http://169.254.169.254", "apiKey": SONARR_KEY}
    refused = await client.post(
        "/api/v1/connections/test", json={"kind": "sonarr", "config": config}
    )
    assert refused.status_code == 200 and refused.json()["ok"] is False
    assert refused.json()["message"].startswith("Sonarr: address not allowed")
    allowed = await client.post(
        "/api/v1/connections/test",
        json={"kind": "sonarr", "config": {**config, "allowLinkLocal": True}},
    )
    assert "address not allowed" not in allowed.json()["message"]


async def test_root_folders_show_local_paths(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    arr_media: MediaSource,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    library = ArrLibrary.build(tmp_path / "media", media=arr_media, remote_root="/data")
    with serve(arr.create_app("sonarr", library, api_key=SONARR_KEY)) as url:
        saved = await create(client, url)
        await media_management(
            roots=[library.media_root / "tv"], mappings=[("/data", str(library.media_root))]
        )
        response = await client.get(f"/api/v1/connections/{saved['id']}/rootfolders")
    assert response.status_code == 200
    assert response.json() == [
        {
            "path": "/data/tv",
            "localPath": str(library.media_root / "tv"),
            "accessible": True,
            "readable": True,
            "writable": True,
            "inLibraryRoots": True,
        },
        {
            "path": "/data/movies",
            "localPath": str(library.media_root / "movies"),
            "accessible": True,
            "readable": True,
            "writable": True,
            "inLibraryRoots": False,
        },
    ]


async def test_root_folders_report_what_parlarr_itself_can_see(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    arr_media: MediaSource,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    """Issue #7: Sonarr reaches both folders, but Parlarr's container mounts the media
    elsewhere. ``accessible`` stays Sonarr's own flag; ``readable`` and ``writable`` are
    Parlarr's own result for the mapped local path."""
    library = ArrLibrary.build(tmp_path / "media", media=arr_media, remote_root="/data")
    elsewhere = tmp_path / "not-mounted"
    with serve(arr.create_app("sonarr", library, api_key=SONARR_KEY)) as url:
        saved = await create(client, url)
        await media_management(roots=[elsewhere], mappings=[("/data", str(elsewhere))])
        response = await client.get(f"/api/v1/connections/{saved['id']}/rootfolders")
    assert response.status_code == 200
    assert [
        (f["localPath"], f["accessible"], f["readable"], f["writable"]) for f in response.json()
    ] == [
        (str(elsewhere / "tv"), True, False, False),
        (str(elsewhere / "movies"), True, False, False),
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write to any folder")
async def test_root_folders_report_a_read_only_folder(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    arr_media: MediaSource,
    media_management: Callable[..., Awaitable[None]],
) -> None:
    library = ArrLibrary.build(tmp_path / "media", media=arr_media, remote_root="/data")
    movies = library.media_root / "movies"
    movies.chmod(0o555)
    try:
        with serve(arr.create_app("sonarr", library, api_key=SONARR_KEY)) as url:
            saved = await create(client, url)
            await media_management(
                roots=[library.media_root], mappings=[("/data", str(library.media_root))]
            )
            response = await client.get(f"/api/v1/connections/{saved['id']}/rootfolders")
    finally:
        movies.chmod(0o755)
    flags = {f["path"]: (f["readable"], f["writable"]) for f in response.json()}
    assert flags == {"/data/tv": (True, True), "/data/movies": (True, False)}


async def test_root_folders_answer_503_while_a_folder_probe_hangs(
    client: httpx2.AsyncClient,
    tmp_path: Path,
    arr_media: MediaSource,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While an earlier probe stays stuck on a hung share past the deadline, the endpoint starts
    no new thread and answers 503."""
    monkeypatch.setattr(media_management, "PROBE_TIMEOUT_S", 0.2)
    library = ArrLibrary.build(tmp_path / "media", media=arr_media, remote_root="/data")
    with serve(arr.create_app("sonarr", library, api_key=SONARR_KEY)) as url:
        saved = await create(client, url)
        assert media_management._probe_running.acquire(blocking=False)
        try:
            response = await client.get(f"/api/v1/connections/{saved['id']}/rootfolders")
        finally:
            media_management._probe_running.release()
    body = response.json()
    assert (response.status_code, body["code"]) == (503, "unavailable")
    assert body["message"] == media_management.ROOTS_HUNG


async def test_root_folders_upstream_failure_is_502(client: httpx2.AsyncClient) -> None:
    with serve(arr.create_app("sonarr", ArrLibrary(Path("/nonexistent"), "/data"))) as url:
        pass
    saved = await create(client, url)
    response = await client.get(f"/api/v1/connections/{saved['id']}/rootfolders")
    assert (response.status_code, response.json()["code"]) == (502, "upstream_error")


async def test_webhook_info_is_paste_ready(
    app: FastAPI, client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    sonarr = await create(client, "http://sonarr.lan:8989")
    radarr = await create(
        client, "http://radarr.lan:7878", kind="radarr", name="Radarr", key=RADARR_KEY
    )
    info = (await client.get(f"/api/v1/connections/{sonarr['id']}/webhook")).json()
    assert info["url"] == f"http://localhost/api/v1/webhook/sonarr?apikey={setup_done.api_key}"
    assert "On File Import" in info["events"] and "On Series Delete" in info["events"]
    assert "Settings → Connect" in info["instructions"]
    assert (
        "Docker Compose stack it is http://parlarr:9797 (the service name)" in info["instructions"]
    )
    movies = (await client.get(f"/api/v1/connections/{radarr['id']}/webhook")).json()
    assert movies["url"].endswith(f"/api/v1/webhook/radarr?apikey={setup_done.api_key}")
    assert "On Movie File Delete" in movies["events"]


async def test_connection_health(
    client: httpx2.AsyncClient,
    sonarr_url: str,
    monkeypatch: pytest.MonkeyPatch,
    arr_library: ArrLibrary,
) -> None:
    assert testers.HEALTH_SOURCES["connections"] is testers.connection_health
    await create(client, sonarr_url, name="Good")
    await create(client, sonarr_url, name="Bad key", key=WRONG)
    await create(client, sonarr_url, name="Off", enabled=False)
    checks = sorted((c.source, c.type, c.message) for c in await testers.connection_health())
    assert checks == [
        ("connection:Bad key", "error", "Sonarr rejected the API key"),
        ("connection:Good", "ok", "Sonarr 4.0.0.0"),
    ]

    hanging = arr.create_app("sonarr", arr_library, api_key=SONARR_KEY)
    hanging.fail("GET /api/v3/system/status", kind="hold", times=None)
    monkeypatch.setattr(testers, "HEALTH_TIMEOUT_S", 0.5)
    try:
        with serve(hanging) as url:
            await create(client, url, name="Hangs")
            started = time.monotonic()
            checks = sorted(
                (c.source, c.type, c.message) for c in await testers.connection_health()
            )
            elapsed = time.monotonic() - started
            hanging.release()
    finally:
        hanging.release()
    assert elapsed < 10
    assert ("connection:Hangs", "error", "no response within 0.5 s") in checks
    assert ("connection:Good", "ok", "Sonarr 4.0.0.0") in checks


async def test_health_refresh_never_sends_a_notification(
    client: httpx2.AsyncClient,
    sonarr_url: str,
    notify_mock: NotifyMock,
    notify_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #131: the post-save and periodic health refresh checked every notifier, and a
    notifier's check sends a real TEST notification (8 in 17 minutes per provider). A refresh
    now delivers nothing; the explicit Test endpoints still send one."""
    runs = 0

    async def probe() -> list[HealthCheck]:
        nonlocal runs
        runs += 1
        return []

    monkeypatch.setitem(testers.HEALTH_SOURCES, "probe", probe)
    monkeypatch.setattr(health, "DEBOUNCE_S", 0.05)
    monkeypatch.setattr(health, "REFRESH_INTERVAL_S", 0.05)
    await create(client, sonarr_url)
    hooks = []
    for kind, config in (
        ("webhook", {"url": f"{notify_url}/hook/parlarr"}),
        ("gotify", {"serverUrl": notify_url, "appToken": GOTIFY_TOKEN}),
    ):
        body = {"kind": kind, "name": kind, "enabled": True, "config": config}
        response = await client.post("/api/v1/connections", json=body)
        assert response.status_code == 201, response.text
        hooks.append(response.json())
    after_save = runs

    async def refreshed_after_save_and_on_interval() -> bool:
        sources = {c.source for c in health._cache}
        return runs >= after_save + 3 and "connection:Sonarr" in sources

    await wait_until(refreshed_after_save_and_on_interval)
    sources = {e["source"] for e in (await client.get("/api/v1/system/health")).json()}
    assert "connection:Sonarr" in sources
    assert not {"connection:webhook", "connection:gotify"} & sources
    assert notify_mock.calls == []

    for hook in hooks:
        tested = await client.post(f"/api/v1/connections/{hook['id']}/test")
        assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
    adhoc = {"kind": "webhook", "config": {"url": f"{notify_url}/hook/parlarr"}}
    tested = await client.post("/api/v1/connections/test", json=adhoc)
    assert tested.status_code == 200 and tested.json()["ok"] is True, tested.text
    assert len(notify_mock.calls) == 3
    assert all("test notification" in c.body.decode() for c in notify_mock.calls)


@pytest.mark.parametrize(
    "config",
    [
        {"baseUrl": "http://sonarr.test/" + "x" * 2048},
        {"baseUrl": "http://sonarr.test", "tagsFilter": ["t"] * 101},
        {"baseUrl": "http://sonarr.test", "tagsFilter": ["t" * 129]},
        {"baseUrl": "http://sonarr.test"} | {f"k{i}": 1 for i in range(64)},
    ],
)
async def test_request_bounds_are_422(client: httpx2.AsyncClient, config: dict) -> None:
    """SEC-20: connection configs and the kind filter are bounded."""
    for path in ("/api/v1/connections", "/api/v1/connections/test"):
        body = {"kind": "sonarr", "name": "Sonarr", "config": config}
        response = await client.post(path, json=body)
        assert (response.status_code, response.json()["code"]) == (422, "validation_error"), path
    long_kind = await client.get("/api/v1/connections", params={"kind": "x" * 33})
    assert long_kind.status_code == 422


async def _fail_and_echo_path(scope: Scope, receive: Receive, send: Send) -> None:
    """A webhook receiver that fails and echoes the request path back."""
    body = json.dumps({"echo": scope["path"]}).encode()
    headers = [(b"content-type", b"application/json")]
    await send({"type": "http.response.start", "status": 500, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _fail_and_echo_path_late(scope: Scope, receive: Receive, send: Send) -> None:
    """A webhook receiver that fails and echoes the request path after 191 characters of
    padding, so the secret segment crosses the 200-character cut of the error body."""
    body = ("." * 190 + " " + scope["path"]).encode()
    await send({"type": "http.response.start", "status": 500, "headers": []})
    await send({"type": "http.response.body", "body": body})


async def test_a_secret_url_part_across_the_body_cut_does_not_leak(
    client: httpx2.AsyncClient,
) -> None:
    """Review of #133: the parts of the secret URL are masked before the error body is cut to
    200 characters, so no first characters of a part that crosses the cut reach the browser."""
    secret = "mysecretwordpath"
    with serve(_fail_and_echo_path_late) as mock:
        config = {"url": f"{mock}/fail/{secret}"}
        response = await client.post(
            "/api/v1/connections/test", json={"kind": "webhook", "config": config}
        )
    message = response.json()["message"]
    assert message == "Webhook answered HTTP 500: " + "." * 190 + " /***/***"


async def test_a_webhook_segment_does_not_mask_the_service_label(
    client: httpx2.AsyncClient,
) -> None:
    """Review round 2 of #133: a secret URL with a /webhook/ segment fails with HTTP 500, and
    the message still names the service; the echoed upstream body stays fully masked."""
    with serve(_fail_and_echo_path) as mock:
        config = {"url": f"{mock}/webhook/3f2a9c1e5b7d"}
        response = await client.post(
            "/api/v1/connections/test", json={"kind": "webhook", "config": config}
        )
    message = response.json()["message"]
    assert message == 'Webhook answered HTTP 500: {"echo": "/***/***"}'


async def test_test_responses_mask_every_part_of_a_secret_url(client: httpx2.AsyncClient) -> None:
    """Issue #133: a server that echoes a secret path segment that does not look like a token
    (a plain word, no digit) never gets it back to the browser: the unsaved and the saved Test
    Test both answer it masked. The connection health source never probes a notification
    connection (issue #131), so it reports nothing for this webhook."""
    secret = "mysecretwordpath"
    with serve(_fail_and_echo_path) as mock:
        config = {"url": f"{mock}/fail/{secret}"}
        unsaved = await client.post(
            "/api/v1/connections/test", json={"kind": "webhook", "config": config}
        )
        created = await client.post(
            "/api/v1/connections",
            json={"kind": "webhook", "name": "Hook", "enabled": True, "config": config},
        )
        assert created.status_code == 201, created.text
        saved = await client.post(f"/api/v1/connections/{created.json()['id']}/test")
        health = [c.message for c in await testers.connection_health()]
    echoed = 'Webhook answered HTTP 500: {"echo": "/***/***"}'
    for response in (unsaved, saved):
        assert response.status_code == 200
        assert (response.json()["ok"], response.json()["message"]) == (False, echoed)
    assert health == []
    assert secret not in unsaved.text + saved.text


def test_redact_check_masks_the_url_parts_of_secrets_only() -> None:
    """Path segments, query values, userinfo and the host of a non-HTTP URL of a secret are
    masked as whole words in the message and the string details; the URLs of fields that are
    not secret, short parts and parts inside longer words stay."""

    class Config(CamelModel):
        base_url: str = "http://plain.example.org/visible/segment"
        url: SecretStr = SecretStr(
            "https://user:hunter@hooks.example.org/api/hook/wordsecret?pass=quiet%20word\n"
            "discord://WebhookId/webhooktoken"
        )

    result = CheckResult(
        ok=False,
        message="hooks.example.org said /api/hook/wordsecret pass=quiet word hunter user, "
        "visible/segment, WebhookId, webhooktoken, Webhook",
        details={
            "echo": "wordsecret",
            "latencyMs": 12,
            "leaves": True,
            "encoded": "%2Fapi%2Fhook%2Fwordsecret",  # a percent-escape is a word boundary
            "upper": "/API/HOOK/WordSecret",  # any case
        },
    )
    cleaned = testers.redact_check(result, Config())
    assert cleaned.message == (
        "hooks.example.org said /api/***/*** pass=*** *** ***, visible/segment, ***, ***, Webhook"
    )
    assert cleaned.details == {
        "echo": "***",
        "latencyMs": 12,
        "leaves": True,
        "encoded": "%2Fapi%2F***%2F***",
        "upper": "/API/***/***",
    }
    plain = CheckResult(ok=True, message="Webhook said /fail/word", details={"echo": "word"})
    assert testers.redact_check(plain, CamelModel()) == plain  # no secret: nothing masked

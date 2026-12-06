"""System → Logs endpoints (01-architecture.md section 9, PR-15 acceptance 3, SEC-62)."""

import json
import logging
import os
import signal
import stat
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api.routes import logs
from parlarr.core import redact
from parlarr.core.logging import log_context
from tests.api.test_restart import call, free_port, pinged, wait_for
from tests.mocks.notify import NotifyMock
from tests.mocks.server import serve
from tests.plugins.app import PASSWORD, SetupDone, make_client

pytestmark = pytest.mark.anyio

SECRET = "sk-ant-invented-0123456789abcdef"


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


def line(
    ts: str, level: str, msg: str, *, job_id: int | None = None, exc: str | None = None
) -> str:
    entry = {
        "ts": ts,
        "level": level,
        "logger": "parlarr.pipeline.runner",
        "msg": msg,
        "requestId": None,
        "jobId": job_id,
        "stage": "translate" if job_id else None,
    }
    if exc:
        entry["exc"] = exc
    return json.dumps(entry, ensure_ascii=False)


def write_rotated(logs_dir: Path) -> None:
    """Older entries in parlarr.log.1 and .2 (oldest last), plus noise that is skipped."""
    traceback = "Traceback (most recent call last):\n  ...\nTimeoutError"
    entries = [
        line("2026-01-15T10:00:00.000+00:00", "info", "Batch 1 of 7 translated", job_id=41),
        "not json at all",
        line("2026-01-15T10:01:00.000+00:00", "error", "Batch 2 failed", job_id=41, exc=traceback),
        line("2026-01-15T10:02:00.000+00:00", "warning", "Café « au lait » slow", job_id=42),
    ]
    (logs_dir / "parlarr.log.1").write_text("\n".join(entries) + "\n")
    oldest = line("2026-01-14T09:00:00.000+00:00", "debug", "Probe of Le Phare Oublié done")
    (logs_dir / "parlarr.log.2").write_text(oldest + "\n")


async def test_log_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for path in ("", "/files", "/files/parlarr.log"):
            response = await anon.get(f"/api/v1/system/logs{path}")
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized")


async def test_viewer_filters_by_level_text_and_job_id(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    """Acceptance 3."""
    write_rotated(app.state.config.logs_dir)

    async def get(**params: object) -> dict[str, object]:
        response = await client.get("/api/v1/system/logs", params=params)
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    by_job = await get(jobId=41)
    assert by_job["totalRecords"] == 2
    messages = [r["message"] for r in by_job["records"]]  # type: ignore[union-attr, index]
    assert messages == ["Batch 2 failed", "Batch 1 of 7 translated"]  # newest first
    failed = by_job["records"][0]  # type: ignore[index]
    assert failed["level"] == "error" and failed["stage"] == "translate" and failed["jobId"] == 41
    assert failed["exception"].endswith("TimeoutError")
    assert failed["ts"] == "2026-01-15T10:01:00Z"

    errors = await get(level="error")
    assert [r["message"] for r in errors["records"]] == ["Batch 2 failed"]  # type: ignore[union-attr, index]
    warnings = await get(level="warning", jobId=42)
    assert warnings["totalRecords"] == 1
    assert (await get(search="CAFÉ « AU"))["totalRecords"] == 1  # case-insensitive, non-ASCII
    assert (await get(search="timeouterror"))["totalRecords"] == 1  # matches the exception
    assert (await get(search='"quoted"'))["totalRecords"] == 0
    oldest = await get(search="phare oublié", level="debug")
    assert oldest["totalRecords"] == 1
    assert (await get(search="phare oublié", level="info"))["totalRecords"] == 0
    bad = await client.get("/api/v1/system/logs", params={"level": "loud"})
    assert (bad.status_code, bad.json()["code"]) == (422, "validation_error")


async def test_viewer_pages_through_entries(tmp_path: Path) -> None:
    (tmp_path / "parlarr.log").write_text(
        "\n".join(line(f"2026-01-15T10:{m:02d}:00+00:00", "info", f"entry {m}") for m in range(7))
    )
    page = logs.read_entries(tmp_path, level=None, search=None, job_id=None, page=2, page_size=3)
    assert page.total_records == 7
    assert [r.message for r in page.records] == ["entry 3", "entry 2", "entry 1"]
    last = logs.read_entries(tmp_path, level=None, search=None, job_id=None, page=3, page_size=3)
    assert [r.message for r in last.records] == ["entry 0"]


async def test_app_log_lines_are_listed_with_their_job_id(
    app: FastAPI, client: httpx2.AsyncClient
) -> None:
    with log_context(job_id=77, stage="render"):
        logging.getLogger("parlarr.renderer.inline").warning("Rendered 28 cues for Les Escargots")
    response = await client.get("/api/v1/system/logs", params={"jobId": 77})
    [entry] = response.json()["records"]
    assert entry["logger"] == "parlarr.renderer.inline" and entry["stage"] == "render"


async def test_files_are_listed_and_downloads_contain_no_registered_secret(
    app: FastAPI, client: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 3: the file handler redacts at write time, and the viewer and the download
    redact again (for a line logged before its secret was registered)."""
    monkeypatch.setattr(redact, "_secrets", set(redact._secrets))
    logs_dir: Path = app.state.config.logs_dir
    early = line("2026-01-15T10:00:00+00:00", "error", f"key {SECRET}", exc=f"Error: {SECRET}")
    (logs_dir / "parlarr.log.1").write_text(early)
    redact.register_secret(SECRET)
    for params in ({}, {"level": "error"}, {"search": "key"}):
        viewer = await client.get("/api/v1/system/logs", params=params)
        assert viewer.json()["totalRecords"] >= 1
        assert SECRET not in viewer.text and redact.MASK in viewer.text
    logging.getLogger("parlarr.translate").warning("calling the API with %s", SECRET)

    listed = (await client.get("/api/v1/system/logs/files")).json()
    assert [f["name"] for f in listed] == ["parlarr.log", "parlarr.log.1"]
    assert listed[0]["size"] > 0 and listed[0]["modifiedAt"].endswith("Z")
    for name in ("parlarr.log", "parlarr.log.1"):
        response = await client.get(f"/api/v1/system/logs/files/{name}")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        assert response.headers["content-disposition"] == f'attachment; filename="{name}"'
        assert SECRET not in response.text and redact.MASK in response.text
    viewer = await client.get("/api/v1/system/logs", params={"search": "calling the API"})
    assert SECRET not in viewer.text


@pytest.mark.parametrize(
    "name", ["parlarr.db", "parlarr.log.6", "parlarr.log.0", "..%2Fparlarr.db", "other.log"]
)
async def test_only_the_log_files_are_served(
    app: FastAPI, client: httpx2.AsyncClient, name: str
) -> None:
    """SEC-62."""
    (app.state.config.logs_dir / "other.log").write_text("x")
    (app.state.config.logs_dir / "parlarr.log.6").write_text("x")
    response = await client.get(f"/api/v1/system/logs/files/{name}")
    assert response.status_code == 404, response.text


HOOK_ID = "104857600012345678"
HOOK_TOKEN = "Inv3nted-Hook_Tok3nAbCdEfGh"
TINY_TOKEN = "1:Q"  # under the 4-character floor: masked where Parlarr itself puts it
SHORT_TOKEN = "73:Qz"
SEARCH_SECRET = "hunter2-never-registered"


@pytest.mark.integration
@pytest.mark.slow
def test_secrets_never_reach_the_logs_of_a_running_server(tmp_path: Path) -> None:
    """Issue #96 against a real ``parlarr serve`` (uvicorn access log on, umask 022): parts of a
    secret URL, log searches for secrets and short notification tokens appear in neither
    parlarr.log, the log viewer, the log download nor stdout; the database files and a backup
    are 0600."""
    port = free_port()
    config = tmp_path / "config"
    env = {
        **os.environ,
        "PARLARR_CONFIG_DIR": str(config),
        "PARLARR_DATABASE_URL": f"sqlite+aiosqlite:///{config}/parlarr.db",
        "PARLARR_LOG_LEVEL": "debug",  # access lines are debug records (issue #133)
    }
    env.pop("PARLARR_URL_BASE", None)
    command = [sys.executable, "-m", "parlarr", "serve", "--host", "127.0.0.1", "--port", str(port)]
    stdout_path = tmp_path / "stdout.txt"
    with serve(NotifyMock()) as mock, stdout_path.open("w") as stdout:
        server = subprocess.Popen(
            command, env=env, stdout=stdout, stderr=subprocess.STDOUT, umask=0o022
        )
        try:
            base = f"http://127.0.0.1:{port}"
            wait_for(lambda: pinged(base))
            credentials = {"username": "admin", "password": PASSWORD}
            call(f"{base}/api/v1/setup/credentials", "POST", body=credentials)
            apikey = [sys.executable, "-m", "parlarr", "apikey"]
            key = subprocess.run(apikey, env=env, capture_output=True, check=True, text=True)
            with httpx2.Client(base_url=base, headers={"X-Api-Key": key.stdout.strip()}) as http:
                discord = {"webhookUrl": f"{mock}/api/webhooks/{HOOK_ID}/{HOOK_TOKEN}"}
                checks = [{"kind": "discord", "config": discord}] + [
                    {
                        "kind": "telegram",
                        "config": {"botToken": t, "chatId": "1", "apiBaseUrl": mock},
                    }
                    for t in (TINY_TOKEN, SHORT_TOKEN)
                ]
                for body in checks:
                    assert http.post("/api/v1/connections/test", json=body).status_code == 200
                # Parts of the secrets on their own in request paths, which uvicorn quotes.
                for part in (HOOK_ID, HOOK_TOKEN, SHORT_TOKEN):
                    http.get(f"/api/v1/connections/{part}")
                for needle in (SEARCH_SECRET, HOOK_TOKEN):
                    assert http.get("/api/v1/system/logs", params={"search": needle}).is_success
                db = config / "parlarr.db"
                files = (db, Path(f"{db}-wal"), Path(f"{db}-shm"))
                backup = http.post("/api/v1/system/backups").json()["name"]
                files += (config / "backups" / backup,)  # holds the same secrets, by design
                modes = {path.name: stat.S_IMODE(path.stat().st_mode) for path in files}
                viewer = http.get("/api/v1/system/logs", params={"pageSize": 500}).text
                download = http.get("/api/v1/system/logs/files/parlarr.log").text
        finally:
            server.send_signal(signal.SIGTERM)
            server.wait(timeout=15)
    log_file = (config / "logs" / "parlarr.log").read_text()
    outputs = {"file": log_file, "viewer": viewer, "download": download}
    outputs["stdout"] = stdout_path.read_text()
    for name, text in outputs.items():
        for secret in (HOOK_ID, HOOK_TOKEN, TINY_TOKEN, SHORT_TOKEN, "73%3AQz", SEARCH_SECRET):
            assert secret not in text, (name, secret)
    # The requests did reach the logs, masked.
    assert "HTTP Request: POST *** " in log_file
    assert log_file.count("/bot***/sendMessage") == 2
    assert log_file.count("GET /api/v1/connections/*** HTTP/1.1") == 3
    assert log_file.count("GET /api/v1/system/logs?search=*** HTTP/1.1") == 2
    assert modes == {
        "parlarr.db": 0o600,
        "parlarr.db-wal": 0o600,
        "parlarr.db-shm": 0o600,
        backup: 0o600,
    }

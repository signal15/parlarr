"""System → Backup endpoints over HTTP (02-contracts.md section 13.1, PR-15 acceptance 1, 2 and
9, SEC-27, SEC-60, SEC-61)."""

import io
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api.routes.backups import RESTORE_STAGED
from parlarr.jobs.maintenance import backup
from tests.jobs.test_backup import manifest, sqlite_db, write_zip
from tests.plugins.app import SetupDone, complete_setup, make_client, running_app

pytestmark = pytest.mark.anyio

ROUTES = [
    ("GET", "/api/v1/system/backups"),
    ("POST", "/api/v1/system/backups"),
    ("GET", "/api/v1/system/backups/parlarr_backup_20260101_000000.zip"),
    ("DELETE", "/api/v1/system/backups/parlarr_backup_20260101_000000.zip"),
    ("POST", "/api/v1/system/backups/parlarr_backup_20260101_000000.zip/restore"),
    ("POST", "/api/v1/system/backups/upload"),
]


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


def staged(app: FastAPI) -> list[str]:
    restore_dir: Path = app.state.config.restore_dir
    return sorted(p.name for p in restore_dir.iterdir()) if restore_dir.exists() else []


async def test_backup_routes_need_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        for method, path in ROUTES:
            response = await anon.request(method, path)
            assert (response.status_code, response.json()["code"]) == (401, "unauthorized"), path


async def test_create_list_download_delete(
    client: httpx2.AsyncClient, app: FastAPI, db_url: str
) -> None:
    created = await client.post("/api/v1/system/backups")
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["kind"] == "manual" and body["size"] > 0 and body["createdAt"].endswith("Z")
    name = body["name"]
    assert (await client.get("/api/v1/system/backups")).json() == [body]

    download = await client.get(f"/api/v1/system/backups/{name}")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/zip"
    assert download.headers["content-disposition"] == f'attachment; filename="{name}"'
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        expected = sorted(
            backup.SQLITE_MEMBERS if backup.is_sqlite(db_url) else backup.POSTGRES_MEMBERS
        )
        assert sorted(archive.namelist()) == expected

    deleted = await client.delete(f"/api/v1/system/backups/{name}")
    assert deleted.status_code == 204
    assert (await client.get("/api/v1/system/backups")).json() == []
    assert (await client.get(f"/api/v1/system/backups/{name}")).status_code == 404


@pytest.mark.parametrize(
    "name",
    ["..%2Fparlarr.db", "parlarr.db", "..%2F..%2Fetc%2Fpasswd", "parlarr_backup_x.zip", "%2E%2E"],
)
async def test_backup_names_outside_the_pattern_are_refused(
    client: httpx2.AsyncClient, app: FastAPI, name: str
) -> None:
    """SEC-27: only the backup name pattern is accepted, never a path (an encoded "/" makes
    the path match no backup route at all: 404 or 405)."""
    outside = app.state.config.config_dir / "parlarr_backup_x.zip"
    outside.write_bytes(b"x")
    for method, suffix in (("GET", ""), ("DELETE", ""), ("POST", "/restore")):
        response = await client.request(method, f"/api/v1/system/backups/{name}{suffix}")
        assert response.status_code in (404, 405), (method, name, response.text)
    assert outside.read_bytes() == b"x"  # a file outside backups/ is never served or deleted


async def test_restore_round_trip_brings_back_settings_and_api_key(db_url: str) -> None:
    """Acceptance 1: back up, change settings and the API key, restore, restart."""
    async with running_app() as app:
        done = await complete_setup(app)
        async with make_client(app, api_key=done.api_key) as client:
            general = (await client.get("/api/v1/settings/general")).json()
            await client.put("/api/v1/settings/general", json={**general, "instanceName": "Before"})
            name = (await client.post("/api/v1/system/backups")).json()["name"]
            await client.put("/api/v1/settings/general", json={**general, "instanceName": "After"})
            new_key = (await client.post("/api/v1/auth/apikey/regenerate")).json()["apiKey"]
        async with make_client(app, api_key=new_key) as client:
            restored = await client.post(f"/api/v1/system/backups/{name}/restore")
            assert restored.status_code == 200, restored.text
            assert restored.json() == {"restartRequired": True, "message": RESTORE_STAGED}
            # Not applied until the restart: the running instance keeps its data.
            current = await client.get("/api/v1/settings/general")
            assert current.json()["instanceName"] == "After"
    async with running_app() as app:
        assert app.state.auth.api_key == done.api_key
        async with make_client(app, api_key=done.api_key) as client:
            general = (await client.get("/api/v1/settings/general")).json()
            assert general["instanceName"] == "Before"
        async with make_client(app, api_key=new_key) as client:
            assert (await client.get("/api/v1/settings/general")).status_code == 401
        assert not (app.state.config.restore_dir / backup.PENDING).exists()


async def test_upload_restores_a_valid_backup(
    client: httpx2.AsyncClient, app: FastAPI, tmp_path: Path, db_url: str
) -> None:
    if not db_url.startswith("sqlite"):
        pytest.skip("SQLite backup format")
    source = write_zip(
        tmp_path / "mine.zip",
        {"manifest.json": manifest(), "parlarr.db": sqlite_db(tmp_path / "db")},
    )
    files = {"file": ("mine.zip", source.read_bytes(), "application/zip")}
    response = await client.post("/api/v1/system/backups/upload", files=files)
    assert response.status_code == 200, response.text
    assert response.json()["restartRequired"] is True
    assert staged(app) == [backup.PENDING]


@pytest.mark.parametrize(
    ("members", "symlink"),
    [
        ({"../evil": b"x"}, None),
        ({"/etc/cron.d/evil": b"x"}, None),
        ({}, "parlarr.db.link"),
        ({"unknown.txt": b"x"}, None),
    ],
)
async def test_upload_of_a_crafted_zip_is_422_and_nothing_is_staged(
    client: httpx2.AsyncClient,
    app: FastAPI,
    tmp_path: Path,
    db_url: str,
    members: dict[str, bytes],
    symlink: str | None,
) -> None:
    """Acceptance 2 at the HTTP layer."""
    if not db_url.startswith("sqlite"):
        pytest.skip("SQLite backup format")
    good = {"manifest.json": manifest(), "parlarr.db": sqlite_db(tmp_path / "db")}
    source = write_zip(tmp_path / "evil.zip", {**good, **members}, symlink=symlink)
    files = {"file": ("evil.zip", source.read_bytes(), "application/zip")}
    response = await client.post("/api/v1/system/backups/upload", files=files)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")
    assert staged(app) == []


async def test_upload_over_2_gb_is_413(client: httpx2.AsyncClient) -> None:
    """SEC-21: the limit applies before the body is read."""
    response = await client.post(
        "/api/v1/system/backups/upload",
        content=b"x",
        headers={
            "Content-Type": "multipart/form-data; boundary=x",
            "Content-Length": str(2**31 + 1),
        },
    )
    assert (response.status_code, response.json()["code"]) == (413, "payload_too_large")

"""App, database and client fixtures (docs/design/04-testing.md section 5.2, PR-03)."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.testclient import TestClient

from parlarr.api import auth, spa
from parlarr.api.app import create_app
from parlarr.core import ffmpeg
from parlarr.core import logging as plog
from parlarr.db.session import create_engine

LOCAL_CLIENT = ("127.0.0.1", 50000)
REMOTE_CLIENT = ("203.0.113.7", 50000)  # TEST-NET-3: never local
BASE_URL = "http://localhost"  # an allowed Host for the local bypass and setup routes
PASSWORD = "correct horse battery"


@dataclass
class SetupDone:
    username: str
    password: str
    api_key: str


_caps: list[ffmpeg.FfmpegCapabilities | None] = []


async def _cached_capabilities(*, timeout: float = 30.0) -> ffmpeg.FfmpegCapabilities:
    """The real capabilities, probed once per session (four ffmpeg runs per app is slow)."""
    if not _caps:
        try:
            _caps.append(await _real_capabilities(timeout=timeout))
        except ffmpeg.FfmpegError:
            _caps.append(None)
    if _caps[0] is None:
        raise ffmpeg.FfmpegError("ffmpeg not available")
    return _caps[0]


_real_capabilities = ffmpeg.capabilities


def _remove_log_handlers() -> None:
    """The app installs handlers on the root logger that write to this test's files."""
    root = logging.getLogger()
    for handler in plog._handlers:
        root.removeHandler(handler)
        handler.close()
    plog._handlers.clear()
    root.setLevel(logging.WARNING)


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary PARLARR_CONFIG_DIR; the other bootstrap variables are cleared."""
    for name in ("PARLARR_PORT", "PARLARR_URL_BASE", "PARLARR_DATABASE_URL", "PARLARR_LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "config"
    monkeypatch.setenv("PARLARR_CONFIG_DIR", str(path))
    return path


async def _pg_admin(url: str, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(sa.text(statement))
    finally:
        await engine.dispose()


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def db_url(
    request: pytest.FixtureRequest, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    """SQLite always; PostgreSQL (own database per test) when PARLARR_TEST_POSTGRES_URL is set."""
    if request.param == "sqlite":
        url = f"sqlite+aiosqlite:///{config_dir}/parlarr.db"
        monkeypatch.setenv("PARLARR_DATABASE_URL", url)
        yield url
        return
    admin_url = os.environ["PARLARR_TEST_POSTGRES_URL"]
    name = f"parlarr_test_{uuid.uuid4().hex[:12]}"
    asyncio.run(_pg_admin(admin_url, f'CREATE DATABASE "{name}"'))
    url = sa.make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("PARLARR_DATABASE_URL", url)
    try:
        yield url
    finally:
        asyncio.run(_pg_admin(admin_url, f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
async def engine(db_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(db_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def _fast_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cheap scrypt and one ffmpeg probe per session; tests that need the real values patch
    them back."""
    monkeypatch.setattr(auth, "SCRYPT_N", 2**10)
    auth.UNTRUSTED_PROXY_PEERS.clear()  # one set object, shared with api/deps.py
    auth.FORWARDER_PEERS.clear()
    monkeypatch.setattr(auth, "ROUTE_FILES", ())  # no default gateway: tests pick their own
    monkeypatch.setattr(ffmpeg, "capabilities", _cached_capabilities)


@asynccontextmanager
async def running_app() -> AsyncIterator[FastAPI]:
    """create_app() from the current environment, inside its lifespan."""
    application = create_app()
    try:
        async with application.router.lifespan_context(application):
            yield application
    finally:
        _remove_log_handlers()


@pytest.fixture
async def app(db_url: str) -> AsyncIterator[FastAPI]:
    async with running_app() as application:
        yield application


def make_client(
    app: FastAPI, client: tuple[str, int] = LOCAL_CLIENT, api_key: str | None = None
) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=app, client=client)
    headers = {"X-Api-Key": api_key} if api_key else {}
    return httpx2.AsyncClient(transport=transport, base_url=BASE_URL, headers=headers)


async def complete_setup(app: FastAPI, password: str = PASSWORD) -> SetupDone:
    async with make_client(app) as client:
        response = await client.post(
            f"{app.state.config.url_base}/api/v1/setup/credentials",
            json={"username": "admin", "password": password},
        )
        assert response.status_code == 204, response.text
    return SetupDone("admin", password, app.state.auth.api_key)


@pytest.fixture
async def api_client(app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    """Local client that sends the API key."""
    async with make_client(app, LOCAL_CLIENT, app.state.auth.api_key) as client:
        yield client


@pytest.fixture
async def anon_client(app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    """Local client without a key."""
    async with make_client(app, LOCAL_CLIENT) as client:
        yield client


@pytest.fixture
async def remote_client(app: FastAPI) -> AsyncIterator[httpx2.AsyncClient]:
    """Client at a public address (203.0.113.7) without a key."""
    async with make_client(app, REMOTE_CLIENT) as client:
        yield client


@pytest.fixture
async def setup_done(app: FastAPI) -> SetupDone:
    """Credentials created through POST /api/v1/setup/credentials."""
    return await complete_setup(app)


@pytest.fixture
def dist_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake frontend build: index.html, a hashed asset and an unhashed file."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><html><head><base href="/"><title>Parlarr</title></head>'
        '<body><div id="root"></div></body></html>'
    )
    (dist / "assets" / "index-abc123.js").write_text("console.log('app')")
    (dist / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
    monkeypatch.setattr(spa, "DIST_DIR", dist)
    return dist


@pytest.fixture
def sync_client(config_dir: Path, db_url: str) -> Iterator[TestClient]:
    """The app in a TestClient thread (its own event loop and lifespan): for WebSocket tests."""
    try:
        with TestClient(create_app(), base_url=BASE_URL, client=LOCAL_CLIENT) as client:
            yield client
    finally:
        _remove_log_handlers()


@pytest.fixture
def ws_setup(sync_client: TestClient) -> str:
    """Complete setup on the TestClient app and return the API key."""
    response = sync_client.post(
        "/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
    )
    assert response.status_code == 204, response.text
    api_key: str = sync_client.app.state.auth.api_key
    return api_key


@pytest.fixture
def ws_connect(sync_client: TestClient) -> Callable[..., Any]:
    """ws_connect(api_key=None, path="/api/v1/ws"): open a WebSocket on the TestClient app."""

    def connect(api_key: str | None = None, path: str = "/api/v1/ws") -> Any:
        query = f"?apikey={api_key}" if api_key else ""
        return sync_client.websocket_connect(f"{path}{query}")

    return connect

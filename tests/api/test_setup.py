"""First run: directories, database, API key and session secret; the setup routes."""

import re
from pathlib import Path

import httpx2
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from parlarr.db.models.core import AppState
from parlarr.db.session import session_scope
from tests.plugins.app import PASSWORD, make_client

pytestmark = pytest.mark.anyio


async def test_fresh_config_dir_is_initialised(app: FastAPI, config_dir: Path) -> None:
    """Acceptance 1."""
    for name in ("logs", "work", "backups", "models", "cache"):
        assert (config_dir / name).is_dir(), name
    assert (config_dir / "logs" / "parlarr.log").is_file()
    async with session_scope() as session:
        state = {row.key: row.value for row in await session.scalars(sa.select(AppState))}
    assert re.fullmatch(r"[0-9a-f]{32}", state["api_key"])
    assert re.fullmatch(r"[0-9a-f]{64}", state["session_secret"])
    assert re.fullmatch(r"[0-9a-f-]{36}", state["instance_id"])
    assert state["setup_wizard_completed"] == "false"
    if app.state.config.database_url.startswith("sqlite"):
        assert (config_dir / "parlarr.db").is_file()


async def test_api_is_setup_required_until_credentials_exist(
    app: FastAPI, api_client: httpx2.AsyncClient, anon_client: httpx2.AsyncClient
) -> None:
    status = await anon_client.get("/api/v1/setup/status")
    assert status.json() == {"setupRequired": True, "wizardCompleted": False, "authMethod": "forms"}
    blocked = await api_client.get("/api/v1/system/status")
    assert (blocked.status_code, blocked.json()["code"]) == (403, "setup_required")
    assert (await anon_client.get("/initialize.json")).json()["code"] == "setup_required"

    created = await anon_client.post(
        "/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
    )
    assert created.status_code == 204
    assert "parlarr_session=" in created.headers["set-cookie"]
    assert (await api_client.get("/api/v1/system/status")).status_code == 200
    # The cookie from setup unlocks initialize.json, which hands the key to the wizard.
    init = await anon_client.get("/initialize.json")
    assert init.json()["apiKey"] == app.state.auth.api_key
    again = await anon_client.post(
        "/api/v1/setup/credentials", json={"username": "other", "password": PASSWORD}
    )
    assert (again.status_code, again.json()["code"]) == (403, "forbidden")


@pytest.mark.parametrize(
    "body",
    [
        {"username": "admin", "password": "short"},
        {"username": "", "password": PASSWORD},
        {"username": "x" * 65, "password": PASSWORD},
        {"username": "admin", "password": "p" * 1025},
        {"password": PASSWORD},
    ],
)
async def test_credentials_are_validated(anon_client: httpx2.AsyncClient, body: object) -> None:
    response = await anon_client.post("/api/v1/setup/credentials", json=body)
    assert (response.status_code, response.json()["code"]) == (422, "validation_error")
    assert PASSWORD not in response.text


async def test_complete_needs_the_key_and_marks_the_wizard(
    app: FastAPI, api_client: httpx2.AsyncClient, anon_client: httpx2.AsyncClient
) -> None:
    await anon_client.post(
        "/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
    )
    assert (await anon_client.post("/api/v1/setup/complete")).status_code == 401
    done = await api_client.post("/api/v1/setup/complete")
    assert done.json() == {"setupRequired": False, "wizardCompleted": True, "authMethod": "forms"}
    assert (await anon_client.get("/initialize.json")).json()["setupWizardCompleted"] is True
    status = await api_client.get("/api/v1/system/status")
    assert status.json()["setupWizardCompleted"] is True
    async with session_scope() as session:
        row = await session.get(AppState, "setup_wizard_completed")
        assert row is not None
        assert row.value == "true"


async def test_state_survives_a_restart(app: FastAPI, anon_client: httpx2.AsyncClient) -> None:
    from tests.plugins.app import running_app

    await anon_client.post(
        "/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
    )
    key = app.state.auth.api_key
    async with running_app() as restarted, make_client(restarted, api_key=key) as client:
        assert restarted.state.auth.api_key == key
        assert (await client.get("/api/v1/system/status")).status_code == 200


CREDENTIALS = {"username": "admin", "password": PASSWORD}


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},
        {"Host": "evil.example:9797"},
        {"Origin": "https://evil.example"},
        {"Origin": "http://localhost:8080"},  # same host, other port
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
async def test_setup_resists_dns_rebinding_and_cross_site_posts(
    app: FastAPI, anon_client: httpx2.AsyncClient, headers: dict[str, str]
) -> None:
    """Acceptance 13 (SEC-15): a rebound host name or a cross-site page cannot create the
    first user."""
    response = await anon_client.post(
        "/api/v1/setup/credentials", json=CREDENTIALS, headers=headers
    )
    assert (response.status_code, response.json()["code"]) == (403, "forbidden")
    assert app.state.auth.setup_required
    # The public status stays readable under any host name (the SPA reads it on every load).
    assert (await anon_client.get("/api/v1/setup/status", headers=headers)).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "192.168.1.10:9797", "Origin": "http://192.168.1.10:9797"},
        {"Host": "[fd00::2]:9797", "Origin": "http://[fd00::2]:9797"},
        {"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
        {"Origin": "http://localhost:80"},
        {"Sec-Fetch-Site": "none"},
    ],
)
async def test_setup_from_an_ip_or_localhost_is_allowed(
    anon_client: httpx2.AsyncClient, headers: dict[str, str]
) -> None:
    response = await anon_client.post(
        "/api/v1/setup/credentials", json=CREDENTIALS, headers=headers
    )
    assert response.status_code == 204, response.text


async def test_allowed_hosts_open_setup_for_a_name(api_client: httpx2.AsyncClient) -> None:
    named = {"Host": "parlarr.home.arpa"}
    assert (await api_client.post("/api/v1/setup/credentials", json=CREDENTIALS)).status_code == 204
    refused = await api_client.post("/api/v1/setup/complete", headers=named)
    assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    assert "IP address or localhost" in refused.json()["message"]
    put = await api_client.put(
        "/api/v1/settings/general", json={"allowedHosts": ["parlarr.home.arpa"]}
    )
    assert put.status_code == 200, put.text
    assert (await api_client.post("/api/v1/setup/complete", headers=named)).status_code == 200

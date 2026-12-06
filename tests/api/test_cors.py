import httpx2
import pytest

from tests.plugins.app import SetupDone

pytestmark = pytest.mark.anyio

ALLOWED = "https://dashboard.example"
PREFLIGHT = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "X-Api-Key"}


async def test_cors_off_by_default(api_client: httpx2.AsyncClient, setup_done: SetupDone) -> None:
    response = await api_client.get("/api/v1/system/status", headers={"Origin": ALLOWED})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    preflight = await api_client.options(
        "/api/v1/system/status", headers={"Origin": ALLOWED, **PREFLIGHT}
    )
    assert "access-control-allow-origin" not in preflight.headers


async def test_cors_allowlist(api_client: httpx2.AsyncClient, setup_done: SetupDone) -> None:
    saved = await api_client.put("/api/v1/settings/general", json={"corsAllowedOrigins": [ALLOWED]})
    assert saved.status_code == 200
    preflight = await api_client.options(
        "/api/v1/system/status", headers={"Origin": ALLOWED, **PREFLIGHT}
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == ALLOWED
    assert "x-api-key" in preflight.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in preflight.headers
    simple = await api_client.get("/api/v1/system/status", headers={"Origin": ALLOWED})
    assert simple.headers["access-control-allow-origin"] == ALLOWED
    other = await api_client.get(
        "/api/v1/system/status", headers={"Origin": "https://evil.example"}
    )
    assert "access-control-allow-origin" not in other.headers
    await api_client.put("/api/v1/settings/general", json={"corsAllowedOrigins": []})
    off = await api_client.get("/api/v1/system/status", headers={"Origin": ALLOWED})
    assert "access-control-allow-origin" not in off.headers


async def test_cors_only_under_the_api_path(
    api_client: httpx2.AsyncClient, anon_client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    """Issue #122: page shells, /initialize.json, /login and /ping never carry CORS headers."""
    saved = await api_client.put("/api/v1/settings/general", json={"corsAllowedOrigins": [ALLOWED]})
    assert saved.status_code == 200
    for path in ("/initialize.json", "/login", "/ping", "/movies", "/apifoo"):
        response = await anon_client.get(path, headers={"Origin": ALLOWED})
        assert "access-control-allow-origin" not in response.headers, path
        preflight = await anon_client.options(path, headers={"Origin": ALLOWED, **PREFLIGHT})
        assert "access-control-allow-origin" not in preflight.headers, path
    denied = await anon_client.get("/api/v1/system/status", headers={"Origin": ALLOWED})
    assert denied.status_code == 401  # API errors still carry it, so a browser can read them
    assert denied.headers["access-control-allow-origin"] == ALLOWED

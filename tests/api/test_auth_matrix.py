"""Every /api/v1 route: setup state, no key, wrong key, header and query key
(docs/design/04-testing.md section 5.3). New routes from later PRs are covered automatically."""

import re

import httpx2
import pytest
from fastapi import FastAPI

from tests.plugins.app import PASSWORD, REMOTE_CLIENT, SetupDone, make_client

pytestmark = pytest.mark.anyio

# Routes that do not take the API key (02-contracts.md section 13.1, auth column).
PUBLIC = {("GET", "/api/v1/setup/status")}
SETUP_ONLY = {("POST", "/api/v1/setup/credentials")}
WRONG_KEY = "0" * 32
# Session routes outside /api/v1 and their status with a session; without one each answers 401
# or redirects to the login page, even with a valid API key. /logout last: it ends the session.
SESSION_ROUTES = {
    "/initialize.json": 200,
    "/api/openapi.json": 200,
    "/api/docs": 200,
    "/api/docs/init.js": 200,
    "/logout": 303,
}


def api_routes(app: FastAPI) -> list[tuple[str, str]]:
    """Every /api/v1 operation, from the OpenAPI document (path parameters filled with 1)."""
    found = []
    for path, operations in app.openapi()["paths"].items():
        if path.startswith("/api/v1/"):
            filled = re.sub(r"\{[^}]+\}", "1", path)
            found += [(method.upper(), filled) for method in sorted(operations)]
    return found


async def call(
    client: httpx2.AsyncClient, method: str, path: str, **kwargs: object
) -> httpx2.Response:
    body = {} if method in ("POST", "PUT", "PATCH") else None
    return await client.request(method, path, json=body, **kwargs)


def assert_error(response: httpx2.Response, status: int, code: str) -> None:
    assert response.status_code == status, (response.request.url, response.text)
    body = response.json()
    assert set(body) == {"code", "message", "details", "requestId"}
    assert body["code"] == code
    assert body["requestId"] == response.headers["x-request-id"]


async def test_matrix_covers_the_pr03_routes(app: FastAPI) -> None:
    routes = set(api_routes(app))
    assert {("GET", "/api/v1/system/status"), ("PUT", "/api/v1/settings/1")} <= routes
    assert routes >= PUBLIC | SETUP_ONLY


async def test_before_setup_everything_is_setup_required(
    app: FastAPI, api_client: httpx2.AsyncClient
) -> None:
    for method, path in api_routes(app):
        response = await call(api_client, method, path)
        if (method, path) in PUBLIC:
            assert response.status_code == 200
        elif (method, path) in SETUP_ONLY:
            assert response.status_code == 422  # reachable; {} is not valid credentials
        else:
            assert_error(response, 403, "setup_required")


async def test_after_setup_no_key_and_wrong_key_are_401(
    app: FastAPI, setup_done: SetupDone
) -> None:
    async with make_client(app) as anon, make_client(app, api_key=WRONG_KEY) as wrong:
        for method, path in api_routes(app):
            if (method, path) in PUBLIC:
                continue
            if (method, path) in SETUP_ONLY:
                assert_error(await call(anon, method, path), 403, "forbidden")
                continue
            assert_error(await call(anon, method, path), 401, "unauthorized")
            # A different IP per route keeps the auth-failure rate limit out of the way.
            app.state.limiter = type(app.state.limiter)()
            assert_error(await call(wrong, method, path), 401, "unauthorized")


async def test_header_and_query_key_are_accepted(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as client:
        for method, path in api_routes(app):
            if (method, path) in PUBLIC | SETUP_ONLY:
                continue
            # Read the key each time: POST /auth/apikey/regenerate replaces it.
            header = {"X-Api-Key": app.state.auth.api_key}
            by_header = await call(client, method, path, headers=header)
            by_query = await call(client, method, path, params={"apikey": app.state.auth.api_key})
            for response in (by_header, by_query):
                assert response.status_code not in (401, 403), (method, path, response.text)


async def test_session_routes_need_the_ui_session(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app, REMOTE_CLIENT, api_key=setup_done.api_key) as client:
        for path in SESSION_ROUTES:
            response = await client.get(path, params={"apikey": setup_done.api_key})
            if response.status_code == 303:
                assert response.headers["location"].startswith("/login"), path
            else:
                assert_error(response, 401, "unauthorized")
        login = await client.post("/login", data={"username": "admin", "password": PASSWORD})
        assert login.status_code == 303
        for path, status in SESSION_ROUTES.items():
            assert (await client.get(path)).status_code == status, path

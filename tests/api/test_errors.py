"""Error shape and code table (01-architecture.md section 10), X-Request-Id, no leaks."""

import json
import logging
import re
from collections.abc import AsyncIterator

import httpx2
import pytest
from fastapi import FastAPI
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from parlarr.api import app as app_module
from parlarr.core import errors
from parlarr.core.http import BlockedDestinationError
from parlarr.core.paths import PathNotAllowedError
from parlarr.core.redact import register_secret
from tests.plugins.app import SetupDone, make_client

pytestmark = pytest.mark.anyio

LEAKED = "leaky-secret-value-42"
JSON = {"Content-Type": "application/json"}


@pytest.fixture
async def failing_app(app: FastAPI) -> FastAPI:
    """Routes that raise, added for these tests only."""

    async def boom() -> None:
        raise RuntimeError(f"database password {LEAKED} rejected")

    async def outside() -> None:
        raise PathNotAllowedError("/media/other-user/secret-film.mkv is outside the roots")

    async def blocked() -> None:
        raise BlockedDestinationError("http://169.254.169.254/ resolves to a link-local address")

    async def limited() -> None:
        raise errors.RateLimited("slow down")

    async def conflict() -> None:
        raise errors.Conflict("job is running", details={"jobId": 3})

    for path, endpoint in [
        ("/test/boom", boom),
        ("/test/outside", outside),
        ("/test/blocked", blocked),
        ("/test/limited", limited),
        ("/test/conflict", conflict),
    ]:
        app.add_api_route(path, endpoint)
        app.router.routes.insert(0, app.router.routes.pop())  # ahead of the SPA fallback
    return app


def check_shape(response: httpx2.Response, status: int, code: str) -> dict[str, object]:
    assert response.status_code == status
    body: dict[str, object] = response.json()
    assert set(body) == {"code", "message", "details", "requestId"}
    assert body["code"] == code
    assert re.fullmatch(r"[0-9a-f]{12}", response.headers["x-request-id"])
    assert body["requestId"] == response.headers["x-request-id"]
    return body


async def test_mapped_errors(failing_app: FastAPI) -> None:
    async with make_client(failing_app) as client:
        outside = check_shape(await client.get("/test/outside"), 403, "path_not_allowed")
        assert "secret-film" not in json.dumps(outside)  # never echo the path
        check_shape(await client.get("/test/blocked"), 422, "blocked_destination")
        limited = await client.get("/test/limited")
        check_shape(limited, 429, "rate_limited")
        assert limited.headers["retry-after"] == "300"
        conflict = check_shape(await client.get("/test/conflict"), 409, "conflict")
        assert conflict["details"] == {"jobId": 3}
        check_shape(await client.get("/api/nothing"), 404, "not_found")
        check_shape(await client.get("/api/v1/nothing-here"), 404, "not_found")
        check_shape(await client.delete("/ping"), 405, "bad_request")


async def test_unhandled_error_is_generic_and_logged_with_request_id(
    failing_app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    register_secret(LEAKED)
    async with make_client(failing_app) as client:
        response = await client.get("/test/boom")
    body = check_shape(response, 500, "internal_error")
    assert body["message"] == "Internal server error"
    assert body["details"] is None
    assert LEAKED not in response.text
    record = next(r for r in caplog.records if r.name == "parlarr.api.app")
    assert record.levelno == logging.ERROR
    assert getattr(record, "request_id", None) == body["requestId"]
    assert LEAKED not in caplog.text
    log_file = failing_app.state.config.logs_dir / "parlarr.log"
    for handler in logging.getLogger().handlers:
        handler.flush()
    lines = [json.loads(line) for line in log_file.read_text().splitlines()]
    entry = next(e for e in lines if e["requestId"] == body["requestId"])
    assert "RuntimeError" in entry["exc"]
    assert LEAKED not in log_file.read_text()


async def test_validation_details_never_echo_input(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await client.post(
            "/api/v1/setup/credentials", json={"username": "admin", "password": "short"}
        )
    body = check_shape(response, 422, "validation_error")
    assert body["details"] == [
        {
            "loc": ["body", "password"],
            "msg": "String should have at least 8 characters",
            "type": "string_too_short",
        }
    ]
    assert '"short"' not in response.text


async def test_request_bodies_over_1_mb_are_413(app: FastAPI, setup_done: SetupDone) -> None:
    """Body limits are enforced while streaming, before parsing (01-architecture.md §12)."""
    big = json.dumps({"instanceName": "x" * app_module.MAX_BODY_BYTES}).encode()

    async def chunks() -> AsyncIterator[bytes]:
        for start in range(0, len(big), 64 * 1024):
            yield big[start : start + 64 * 1024]

    async with make_client(app, api_key=setup_done.api_key) as client:
        declared = await client.put("/api/v1/settings/general", content=big)
        check_shape(declared, 413, "payload_too_large")
        # No Content-Length (chunked): refused once the streamed bytes pass the limit.
        streamed = await client.put("/api/v1/settings/general", content=chunks())
        check_shape(streamed, 413, "payload_too_large")
        form = await client.post("/login", data={"username": "admin", "password": "x" * 2**20})
        check_shape(form, 413, "payload_too_large")
        exactly = json.dumps({"instanceName": "ok"}).encode().ljust(app_module.MAX_BODY_BYTES)
        assert (
            await client.put("/api/v1/settings/general", content=exactly, headers=JSON)
        ).status_code == 200


async def test_backup_upload_may_be_larger() -> None:
    async def read_body(scope: Scope, receive: Receive, send: Send) -> None:
        size, more = 0, True
        while more:
            message = await receive()
            size, more = size + len(message.get("body", b"")), message.get("more_body", False)
        await Response(str(size))(scope, receive, send)

    limited = app_module.BodyLimitMiddleware(read_body, upload_path="/base/api/v1/upload")
    body = b"x" * (app_module.MAX_BODY_BYTES + 1)
    transport = httpx2.ASGITransport(app=limited)
    async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as client:
        assert (await client.post("/base/api/v1/upload", content=body)).text == str(len(body))
        assert (await client.post("/other", content=body)).status_code == 413

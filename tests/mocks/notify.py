"""Notification sinks (docs/design/04-testing.md section 8.9): one app that records every HTTP
notification kind.

| Kind | Endpoint |
|---|---|
| webhook | ``POST``/``PUT /hook/{name}`` → 200 ``{}`` |
| apprise | ``POST /notify/`` with ``{"urls", "title", "body", "type"}`` → 200; no urls → 400 |
| discord | ``POST /api/webhooks/{id}/{token}`` (``content`` or ``embeds``) → 204 |
| telegram | ``POST /bot{token}/sendMessage`` → ``{"ok": true, ...}``; bad token → 401 |
| ntfy | ``POST /{topic}`` (headers) or ``POST /`` with JSON ``{"topic", ...}`` |
| gotify | ``POST /message`` (``X-Gotify-Key`` or ``?token=``) → message; bad token → 401 |

Rate limits are injected with ``fail("POST /api/webhooks/*", status=429, body=DISCORD_429)``.
"""

from __future__ import annotations

import itertools
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from tests.mocks.base import MockServer

TELEGRAM_TOKEN = "123456:telegram-test-token"
GOTIFY_TOKEN = "gotify-test-token"
NTFY_TOKEN = "tk_ntfytesttoken"
DISCORD_429 = {"message": "You are being rate limited.", "retry_after": 0.1, "global": False}
GOTIFY_401 = {
    "error": "Unauthorized",
    "errorCode": 401,
    "errorDescription": "you need to provide a valid access token or user credentials to access "
    "this api",
}


def error_body(status: int, message: str) -> dict[str, Any]:
    return {"message": message, "code": status}


class NotifyMock(MockServer):
    def __init__(self) -> None:
        self._ids = itertools.count(1)
        routes = [
            Route("/hook/{name}", self.hook, methods=["POST", "PUT"]),
            Route("/notify/", self.apprise, methods=["POST"]),
            Route("/api/webhooks/{id}/{token}", self.discord, methods=["POST"]),
            Route("/bot{token}/sendMessage", self.telegram, methods=["POST"]),
            Route("/message", self.gotify, methods=["POST"]),
            Route("/", self.ntfy_json, methods=["POST"]),
            Route("/{topic}", self.ntfy_topic, methods=["POST"]),
        ]
        super().__init__(Starlette(routes=routes), error_body=error_body)

    async def hook(self, request: Request) -> JSONResponse:
        return JSONResponse({})

    async def apprise(self, request: Request) -> JSONResponse:
        body = await request.json()
        if not body.get("urls"):
            return JSONResponse({"error": "no urls"}, 400)
        return JSONResponse({})

    async def discord(self, request: Request) -> Response:
        body = await request.json()
        if not body.get("content") and not body.get("embeds"):
            return JSONResponse({"message": "Cannot send an empty message", "code": 50006}, 400)
        return Response(status_code=204)

    async def telegram(self, request: Request) -> JSONResponse:
        if request.path_params["token"] != TELEGRAM_TOKEN:
            body = {"ok": False, "error_code": 401, "description": "Unauthorized"}
            return JSONResponse(body, 401)
        return JSONResponse({"ok": True, "result": {"message_id": next(self._ids)}})

    async def gotify(self, request: Request) -> JSONResponse:
        token = request.headers.get("x-gotify-key") or request.query_params.get("token")
        if token != GOTIFY_TOKEN:
            return JSONResponse(GOTIFY_401, 401)
        body = await request.json()
        return JSONResponse({"id": next(self._ids), "appid": 1, **body})

    def _ntfy(self, request: Request, topic: str, message: str) -> JSONResponse:
        auth = request.headers.get("authorization")
        if auth is not None and auth != f"Bearer {NTFY_TOKEN}":
            return JSONResponse({"code": 40101, "http": 401, "error": "unauthorized"}, 401)
        return JSONResponse(
            {"id": f"mock{next(self._ids)}", "event": "message", "topic": topic, "message": message}
        )

    async def ntfy_json(self, request: Request) -> JSONResponse:
        body = await request.json()
        return self._ntfy(request, str(body.get("topic")), str(body.get("message")))

    async def ntfy_topic(self, request: Request) -> JSONResponse:
        text = (await request.body()).decode()
        return self._ntfy(request, request.path_params["topic"], text)


def create_app() -> NotifyMock:
    return NotifyMock()

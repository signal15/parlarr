"""Shared machinery for the ASGI mock servers (docs/design/04-testing.md section 8).

Copied verbatim from the design doc by the first PR that needs it, so parallel PRs add
identical files.
"""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import json
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

FAULT_KINDS = ("status", "malformed", "empty", "timeout", "hold")


@dataclass
class RecordedCall:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]  # lower-case names
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "path": self.path,
            "query": self.query,
            "headers": self.headers,
            "bodySize": len(self.body),
            "bodyBase64": base64.b64encode(self.body[:65536]).decode(),
        }


@dataclass
class Fault:
    match: str  # "METHOD /path-glob", e.g. "POST /v1/messages" or "* /api/v3/*"
    kind: str = "status"  # one of FAULT_KINDS
    status: int = 500
    body: Any = None  # JSON body for kind="status"; None = the mock's native error body
    headers: dict[str, str] = field(default_factory=dict)
    delay_s: float = 5.0  # kind="timeout": sleep before answering normally
    times: int | None = 1  # None = every matching request until reset()

    def matches(self, method: str, path: str) -> bool:
        want_method, _, want_path = self.match.partition(" ")
        return want_method in ("*", method) and fnmatch.fnmatchcase(path, want_path)


class MockServer:
    """ASGI wrapper around a mock app.

    Records every call, applies injected faults and serves the /__mock/* control routes.
    """

    def __init__(self, app: ASGIApp, *, error_body: Callable[[int, str], Any]) -> None:
        self.app = app
        self.error_body = error_body
        self.latency_s = 0.0
        self._calls: list[RecordedCall] = []
        self._faults: list[Fault] = []
        self._lock = threading.Lock()
        self._released = threading.Event()

    # Python API (in-process tests)
    @property
    def calls(self) -> list[RecordedCall]:
        with self._lock:
            return list(self._calls)

    def calls_to(self, method: str, path_glob: str) -> list[RecordedCall]:
        return [
            c for c in self.calls if c.method == method and fnmatch.fnmatchcase(c.path, path_glob)
        ]

    def fail(self, match: str, **kwargs: Any) -> Fault:
        fault = Fault(match, **kwargs)
        if fault.kind not in FAULT_KINDS:
            raise ValueError(f"unknown fault kind {fault.kind!r}")
        with self._lock:
            self._faults.append(fault)
        return fault

    def release(self) -> None:
        self._released.set()

    def reset(self) -> None:
        with self._lock:
            self._calls.clear()
            self._faults.clear()
        self.latency_s = 0.0
        self._released.clear()

    def _take_fault(self, method: str, path: str) -> Fault | None:
        with self._lock:
            for fault in self._faults:
                if fault.matches(method, path):
                    if fault.times is not None:
                        fault.times -= 1
                        if fault.times <= 0:
                            self._faults.remove(fault)
                    return fault
        return None

    # ASGI
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        body = await request.body()
        method, path = scope["method"], scope["path"]
        if path.startswith("/__mock/"):
            await self._control(method, path, body)(scope, receive, send)
            return
        call = RecordedCall(
            method=method,
            path=path,
            query=parse_qs(scope.get("query_string", b"").decode()),
            headers={k.decode().lower(): v.decode() for k, v in scope["headers"]},
            body=body,
        )
        with self._lock:
            self._calls.append(call)
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        fault = self._take_fault(method, path)
        if fault is not None:
            if fault.kind == "status":
                payload = (
                    fault.body
                    if fault.body is not None
                    else self.error_body(fault.status, "injected fault")
                )
                await JSONResponse(payload, fault.status, headers=fault.headers)(
                    scope, receive, send
                )
                return
            if fault.kind == "malformed":
                await Response(b'{"truncated": [', 200, media_type="application/json")(
                    scope, receive, send
                )
                return
            if fault.kind == "empty":
                await Response(b"", 200, media_type="application/json")(scope, receive, send)
                return
            if fault.kind == "timeout":
                await asyncio.sleep(fault.delay_s)
            elif fault.kind == "hold":
                await asyncio.to_thread(self._released.wait, 60)

        sent = False

        async def replay() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _control(self, method: str, path: str, body: bytes) -> Response:
        if method == "GET" and path == "/__mock/calls":
            return JSONResponse([c.to_dict() for c in self.calls])
        if method == "POST" and path == "/__mock/faults":
            data = json.loads(body)
            return JSONResponse(asdict(self.fail(data.pop("match"), **data)))
        if method == "POST" and path == "/__mock/latency":
            self.latency_s = float(json.loads(body)["seconds"])
            return JSONResponse({"latencyS": self.latency_s})
        if method == "POST" and path == "/__mock/release":
            self.release()
            return JSONResponse({})
        if method == "POST" and path == "/__mock/reset":
            self.reset()
            return JSONResponse({})
        return JSONResponse({"error": "unknown control route"}, 404)

"""FastAPI application factory: routers, middleware, error handlers, URL base."""

import importlib
import logging
import pkgutil
import secrets
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import RedirectResponse
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from parlarr import APP_NAME, __version__
from parlarr.api import errors, public, routes, spa, ws
from parlarr.api.deps import require_api_key
from parlarr.api.lifespan import lifespan
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.config import BootstrapConfig, load_bootstrap
from parlarr.core.logging import log_context
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.service import get_service

log = logging.getLogger(__name__)

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
]
CSP = (
    b"default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    b"connect-src 'self' ws: wss:; frame-ancestors 'none'"
)
MAX_BODY_BYTES = 1024**2
MAX_UPLOAD_BYTES = 2 * 1024**3
UPLOAD_PATH = "/api/v1/system/backups/upload"  # PR-15's backup upload, the only large body


class BodyLimitMiddleware:
    """Request body limits, enforced while the body streams in and before it is parsed:
    2 GB for the backup upload, 1 MB for everything else (01-architecture.md section 12)."""

    def __init__(self, app: ASGIApp, upload_path: str) -> None:
        self.app = app
        self.upload_path = upload_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = MAX_UPLOAD_BYTES if scope["path"] == self.upload_path else MAX_BODY_BYTES
        message = f"The request body is larger than {limit // 1024**2} MB"
        length = Headers(scope=scope).get("content-length", "")
        if length.isdigit() and int(length) > limit:
            await errors.error_response(413, "payload_too_large", message)(scope, receive, send)
            return
        received = 0

        async def limited() -> Message:
            nonlocal received
            chunk = await receive()
            if chunk["type"] == "http.request":
                received += len(chunk.get("body", b""))
                if received > limit:
                    # FastAPI re-raises HTTPException from body parsing; the handler renders it.
                    raise HTTPException(413, message)
            return chunk

        await self.app(scope, limited, send)


class RequestContextMiddleware:
    """Request id (``X-Request-Id``, also bound for logging), security headers and the SPA CSP
    (unless the route set its own, like ``/api/docs``), and the generic 500 response for
    unhandled errors."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        request_id = secrets.token_hex(6)
        started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = list(message.get("headers", []))
                if not any(name.lower() == b"content-security-policy" for name, _ in headers):
                    headers.append((b"content-security-policy", CSP))
                headers += [(b"x-request-id", request_id.encode()), *SECURITY_HEADERS]
                message["headers"] = headers
            await send(message)

        with log_context(request_id=request_id):
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception:
                log.exception("unhandled error in %s %s", scope.get("method", "WS"), scope["path"])
                if scope["type"] != "http" or started:
                    raise
                await errors.internal_error()(scope, receive, send_wrapper)


class SettingsCorsMiddleware:
    """CORS from ``general.cors_allowed_origins`` (exact origins, no credentials) for paths under
    ``api_prefix`` only, so page shells, ``/initialize.json`` and ``/login`` never carry it; off
    when the list is empty. Rebuilt when the setting changes."""

    def __init__(self, app: ASGIApp, api_prefix: str) -> None:
        self.app = app
        self.api_prefix = api_prefix
        self._cached: tuple[tuple[str, ...], ASGIApp] = ((), app)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.api_prefix):
            await self.app(scope, receive, send)
            return
        try:
            origins = tuple(get_service().get_cached(GeneralSettings).cors_allowed_origins)
        except RuntimeError:  # before start-up finished
            origins = ()
        if origins != self._cached[0]:
            inner: ASGIApp = self.app
            if origins:
                inner = CORSMiddleware(
                    self.app,
                    allow_origins=list(origins),
                    allow_methods=["GET", "POST", "PUT", "DELETE"],
                    allow_headers=["X-Api-Key", "Content-Type"],
                    expose_headers=["X-Request-Id", "Retry-After"],
                )
            self._cached = (origins, inner)
        await self._cached[1](scope, receive, send)


def _discovered_routers() -> list[APIRouter]:
    found = []
    for info in pkgutil.iter_modules(routes.__path__):
        module = importlib.import_module(f"{routes.__name__}.{info.name}")
        found.append(module.router)
    return found


def create_app(config: BootstrapConfig | None = None) -> FastAPI:
    config = config or load_bootstrap()
    base = config.url_base
    # The schema and the docs are session routes in api/public.py, not FastAPI's public ones.
    app = FastAPI(
        title=APP_NAME,
        version=__version__,
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        generate_unique_id_function=lambda route: route.name,
    )
    app.state.config = config
    errors.install(app)
    if base:
        # {urlBase} -> {urlBase}/ with a relative Location: Starlette's own slash redirect is
        # absolute, built from the Host and scheme that a TLS reverse proxy rewrites.
        async def to_base(request: Request) -> RedirectResponse:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{base}/{query}", status_code=307)

        app.add_route(base, to_base, include_in_schema=False)
    api = APIRouter(
        prefix=f"{base}/api/v1", dependencies=[Depends(require_api_key)], responses=ERROR_RESPONSES
    )
    for router in _discovered_routers():
        api.include_router(router)
    app.include_router(public.router, prefix=base)
    app.include_router(api)
    app.include_router(ws.router, prefix=f"{base}/api/v1")
    app.include_router(spa.router, prefix=base)  # last: the SPA fallback matches every path

    app.add_middleware(BodyLimitMiddleware, upload_path=f"{base}{UPLOAD_PATH}")
    app.add_middleware(SettingsCorsMiddleware, api_prefix=f"{base}/api/")
    app.add_middleware(RequestContextMiddleware)
    return app


def openapi_document(config: BootstrapConfig | None = None) -> dict[str, Any]:
    return create_app(config).openapi()

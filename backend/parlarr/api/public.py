"""Routes outside ``/api/v1``: ping, initialize.json, login, logout and the API docs."""

import json
from html import escape
from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from parlarr import APP_NAME, __version__
from parlarr.api import auth
from parlarr.api.deps import (
    auth_state,
    general_settings,
    limiter,
    require_ui_session,
    ui_authorized,
)
from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.spa import page_gate
from parlarr.core.errors import RateLimited
from parlarr.core.models import CamelModel
from parlarr.settings.sections.ui import UiSettings
from parlarr.settings.service import get_service

router = APIRouter(tags=["public"])

# Swagger UI for /api/docs: exact version and SRI hashes (sha384 of the jsDelivr files).
SWAGGER_UI_VERSION = "5.36.0"
SWAGGER_UI_CDN = f"https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_UI_VERSION}"
SWAGGER_UI_JS_SRI = "sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+"
SWAGGER_UI_CSS_SRI = "sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc"
DOCS_CSP = (
    "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' https://cdn.jsdelivr.net; img-src 'self' data:; connect-src 'self'; "
    "frame-ancestors 'none'"
)
_NO_CACHE = {"Cache-Control": "no-cache"}


class PingResponse(CamelModel):
    status: str


class InitializeResponse(CamelModel):
    api_key: str
    url_base: str
    version: str
    instance_name: str
    theme: str
    auth_method: str
    setup_wizard_completed: bool


def safe_return_url(value: str | None, url_base: str) -> str:
    """Same-origin paths under the URL base only; anything else goes to the home page."""
    home = f"{url_base}/"
    if not value or "\\" in value or any(ord(c) < 0x20 for c in value):
        return home
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or not value.startswith("/") or value.startswith("//"):
        return home
    if url_base and not (parts.path == url_base or parts.path.startswith(home)):
        return home
    return value


@router.get("/ping", response_model=PingResponse)
async def ping() -> PingResponse:
    """Unauthenticated liveness check (Docker healthcheck)."""
    return PingResponse(status="OK")


@router.get(
    "/initialize.json",
    response_model=InitializeResponse,
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_ui_session)],
)
async def initialize(request: Request, response: Response) -> InitializeResponse:
    """What the SPA needs after login, including the API key (UI session required)."""
    state, general = auth_state(request), general_settings()
    response.headers["Cache-Control"] = "no-store"
    return InitializeResponse(
        api_key=state.api_key,
        url_base=request.app.state.config.url_base,
        version=__version__,
        instance_name=general.instance_name,
        theme=get_service().get_cached(UiSettings).theme,
        auth_method=general.auth_method,
        setup_wizard_completed=state.wizard_completed,
    )


@router.post("/login", status_code=303, response_class=RedirectResponse)
async def login(
    request: Request,
    username: Annotated[str, Form(max_length=64)],
    password: Annotated[str, Form(max_length=1024)],
    remember_me: Annotated[bool, Form(alias="rememberMe")] = False,
    return_url: Annotated[str | None, Form(alias="returnUrl", max_length=2048)] = None,
) -> RedirectResponse:
    """Forms login: sets the session cookie and redirects to ``returnUrl`` (same origin)."""
    state, general = auth_state(request), general_settings()
    auth.check_same_origin(request, general)
    base = request.app.state.config.url_base
    if state.setup_required or state.user is None:
        return RedirectResponse(f"{base}/setup", status_code=303)
    ip = auth.client_ip(request, general)
    try:
        ok = await auth.check_credentials(state, limiter(request), ip, username, password)
    except RateLimited:
        return RedirectResponse(f"{base}/login?error=rate_limited", status_code=303)
    if not ok:
        target = f"{base}/login?error=1"
        if return_url:
            target += f"&returnUrl={quote(safe_return_url(return_url, base), safe='')}"
        return RedirectResponse(target, status_code=303)
    response = RedirectResponse(safe_return_url(return_url, base), status_code=303)
    auth.set_session_cookie(
        response, request, state, state.user, general, remember=remember_me, url_base=base
    )
    return response


@router.get(
    "/api/openapi.json", include_in_schema=False, dependencies=[Depends(require_ui_session)]
)
async def openapi_json(request: Request) -> JSONResponse:
    """The OpenAPI document (UI session required, like ``/initialize.json``)."""
    return JSONResponse(request.app.openapi(), headers={"Cache-Control": "no-store"})


@router.get("/api/docs", include_in_schema=False)
async def api_docs(request: Request) -> Response:
    """Swagger UI page: no inline script, SRI-pinned CDN assets and its own CSP."""
    gate = await page_gate(request)
    if gate is not None:
        return gate
    init = escape(f"{request.app.state.config.url_base}/api/docs/init.js")
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(APP_NAME)} API</title>"
        f'<link rel="stylesheet" href="{SWAGGER_UI_CDN}/swagger-ui.css" '
        f'integrity="{SWAGGER_UI_CSS_SRI}" crossorigin="anonymous"></head>'
        '<body><div id="swagger-ui"></div>'
        f'<script src="{SWAGGER_UI_CDN}/swagger-ui-bundle.js" '
        f'integrity="{SWAGGER_UI_JS_SRI}" crossorigin="anonymous"></script>'
        f'<script src="{init}"></script></body></html>'
    )
    return HTMLResponse(html, headers={"Content-Security-Policy": DOCS_CSP, **_NO_CACHE})


@router.get(
    "/api/docs/init.js", include_in_schema=False, dependencies=[Depends(require_ui_session)]
)
async def api_docs_init(request: Request) -> Response:
    """Points Swagger UI at the OpenAPI document (a file, because the CSP forbids inline JS)."""
    url = json.dumps(f"{request.app.state.config.url_base}/api/openapi.json")
    script = f'window.ui = SwaggerUIBundle({{url: {url}, dom_id: "#swagger-ui"}});\n'
    return Response(script, media_type="text/javascript", headers=_NO_CACHE)


@router.get("/logout", status_code=303, response_class=RedirectResponse)
async def logout(request: Request) -> RedirectResponse:
    """Clears the session cookie and goes to the login page."""
    base = request.app.state.config.url_base
    response = RedirectResponse(f"{base}/login", status_code=303)
    if not auth_state(request).setup_required and await ui_authorized(request):
        response.delete_cookie(
            auth.SESSION_COOKIE, path=base or "/", httponly=True, samesite="strict"
        )
    return response

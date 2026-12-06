"""FastAPI dependencies: auth state, the API key check and the UI session check."""

from fastapi import Request, Security
from fastapi.security import APIKeyHeader, APIKeyQuery
from starlette.requests import HTTPConnection

from parlarr import APP_NAME
from parlarr.api import auth
from parlarr.core.errors import Forbidden, SetupRequired, Unauthorized
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.service import get_service

# /api/v1 routes that do not take the API key (02-contracts.md section 13.1, auth column):
# "none" = always public, "setup" = public only while no user exists.
SETUP_ROUTES = {"/api/v1/setup/status": "none", "/api/v1/setup/credentials": "setup"}

# Proxy peers outside trusted_proxies seen since start-up (the same set object as auth's, which
# records them in client_ip; read by the "auth" health source of api/testers.py).
UNTRUSTED_PROXY_PEERS = auth.UNTRUSTED_PROXY_PEERS

_header = APIKeyHeader(name="X-Api-Key", auto_error=False)
_query = APIKeyQuery(name="apikey", auto_error=False)


def auth_state(conn: HTTPConnection) -> auth.AuthState:
    state: auth.AuthState = conn.app.state.auth
    return state


def limiter(conn: HTTPConnection) -> auth.RateLimiter:
    rate_limiter: auth.RateLimiter = conn.app.state.limiter
    return rate_limiter


def general_settings() -> GeneralSettings:
    return get_service().get_cached(GeneralSettings)


def setup_required_error() -> SetupRequired:
    return SetupRequired("Create the login credentials in the setup wizard first")


async def require_api_key(
    request: Request,
    header: str | None = Security(_header),
    query: str | None = Security(_query),
) -> None:
    """Parent dependency of every ``/api/v1`` route."""
    state = auth_state(request)
    # The setup routes have no path parameters, so the request path identifies them.
    mode = SETUP_ROUTES.get(request.url.path.removeprefix(request.app.state.config.url_base))
    if mode == "none":
        return
    if mode == "setup":
        if not state.setup_required:
            raise Forbidden("Setup is already complete")
        return
    if state.setup_required:
        raise setup_required_error()
    ip = auth.client_ip(request, general_settings())
    auth.check_api_key(state, limiter(request), ip, header or query)


def basic_challenge(general: GeneralSettings) -> dict[str, str] | None:
    if general.auth_method != "basic":
        return None
    return {"WWW-Authenticate": f'Basic realm="{APP_NAME}", charset="UTF-8"'}


async def ui_authorized(conn: HTTPConnection) -> bool:
    """Local-address bypass, a valid session cookie, or (Basic mode) valid credentials."""
    general, state = general_settings(), auth_state(conn)
    local_bypass = general.authentication_required == "disabledForLocalAddresses"
    if local_bypass and auth.is_local_request(conn, general):
        return True
    if auth.session_valid(state, conn.cookies.get(auth.SESSION_COOKIE)):
        return True
    credentials = auth.parse_basic(conn.headers.get("authorization"))
    if credentials and general.auth_method == "basic":
        ip = auth.client_ip(conn, general)
        return await auth.check_credentials(state, limiter(conn), ip, *credentials)
    return False


async def require_ui_session(request: Request) -> None:
    if auth_state(request).setup_required:
        raise setup_required_error()
    if not await ui_authorized(request):
        raise Unauthorized(
            "Log in to the web interface first", headers=basic_challenge(general_settings())
        )


async def require_first_run_origin(request: Request) -> None:
    """``/api/v1/setup/*`` posts: an allowed ``Host`` (DNS rebinding) and a same-origin
    request (01-architecture.md section 12)."""
    general = general_settings()
    if not auth.host_allowed(request, general):
        raise Forbidden("Open Parlarr by IP address or localhost to finish setup")
    auth.check_same_origin(request, general)

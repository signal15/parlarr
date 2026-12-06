"""Credentials and API key management (Settings → General → Security)."""

from fastapi import APIRouter, Request, Response
from pydantic import Field

from parlarr.api import auth, ws
from parlarr.api.deps import auth_state, general_settings, limiter
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.errors import Forbidden
from parlarr.core.models import CamelModel

router = APIRouter(prefix="/auth", tags=["auth"], responses=ERROR_RESPONSES)


class CredentialsUpdate(CamelModel):
    current_password: str = Field(max_length=1024)
    username: str = Field(min_length=1, max_length=64)
    new_password: str | None = Field(None, min_length=8, max_length=1024)


class ApiKeyResponse(CamelModel):
    api_key: str


@router.put("/credentials", status_code=204, response_class=Response)
async def update_credentials(body: CredentialsUpdate, request: Request) -> Response:
    """Change the username and/or password; the current password is required. The response
    carries a fresh session cookie because a new password invalidates existing sessions."""
    state, general = auth_state(request), general_settings()
    user = state.user
    ip = auth.client_ip(request, general)
    if user is None or not await auth.check_credentials(
        state, limiter(request), ip, user.username, body.current_password
    ):
        raise Forbidden("The current password is incorrect")
    password_hash = (
        await auth.to_thread_hash(body.new_password) if body.new_password else user.password_hash
    )
    state.user = await auth.save_user(body.username, password_hash)
    response = Response(status_code=204)
    auth.set_session_cookie(
        response,
        request,
        state,
        state.user,
        general,
        remember=False,
        url_base=request.app.state.config.url_base,
    )
    return response


@router.post("/apikey/regenerate", response_model=ApiKeyResponse)
async def regenerate_api_key(request: Request) -> ApiKeyResponse:
    """Replace the API key; the old key stops working immediately, also for open WebSockets."""
    key = await auth.regenerate_api_key(auth_state(request))
    await ws.hub.revoke()
    return ApiKeyResponse(api_key=key)

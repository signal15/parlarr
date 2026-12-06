"""First-run setup: status (public), credentials (only while no user exists), complete."""

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from parlarr.api import auth
from parlarr.api.deps import auth_state, general_settings, require_first_run_origin
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.errors import Forbidden
from parlarr.core.models import CamelModel
from parlarr.jobs.maintenance import usage

router = APIRouter(prefix="/setup", tags=["setup"], responses=ERROR_RESPONSES)


class SetupStatus(CamelModel):
    setup_required: bool
    wizard_completed: bool
    auth_method: str


class SetupCredentials(CamelModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=1024)


def _status(request: Request) -> SetupStatus:
    state = auth_state(request)
    return SetupStatus(
        setup_required=state.setup_required,
        wizard_completed=state.wizard_completed,
        auth_method=general_settings().auth_method,
    )


@router.get("/status", response_model=SetupStatus)
async def get_setup_status(request: Request) -> SetupStatus:
    """Public: whether credentials exist and whether the wizard has finished."""
    return _status(request)


@router.post(
    "/credentials",
    status_code=204,
    response_class=Response,
    dependencies=[Depends(require_first_run_origin)],
)
async def create_setup_credentials(body: SetupCredentials, request: Request) -> Response:
    """Create the UI user (only while none exists) and log the browser in."""
    state = auth_state(request)
    async with state.setup_lock:
        if not state.setup_required:
            raise Forbidden("Setup is already complete")
        password_hash = await auth.to_thread_hash(body.password)
        state.user = await auth.save_user(body.username, password_hash)
    response = Response(status_code=204)
    auth.set_session_cookie(
        response,
        request,
        state,
        state.user,
        general_settings(),
        remember=False,
        url_base=request.app.state.config.url_base,
    )
    return response


@router.post(
    "/complete", response_model=SetupStatus, dependencies=[Depends(require_first_run_origin)]
)
async def complete_setup(request: Request) -> SetupStatus:
    """Mark the setup wizard finished."""
    state = auth_state(request)
    await auth.set_app_state("setup_wizard_completed", "true")
    state.wizard_completed = True
    await usage.ping_soon()  # the anonymous usage ping may start from now (brief D22)
    return _status(request)

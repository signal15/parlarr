"""``POST /api/v1/system/restart`` (01-architecture.md section 2.2, D-A11).

The route answers 202, tells WebSocket clients that a restart follows and asks uvicorn to shut
down gracefully. The lifespan runs the normal shutdown sequence and then calls ``exec_self``,
which replaces the process with a fresh ``python -m parlarr`` (same PID, same arguments), so it
works the same in Docker and on bare metal.
"""

import os
import signal
import sys

import uvicorn
from fastapi import APIRouter, BackgroundTasks, Request, Response

from parlarr import APP_NAME
from parlarr.api import ws
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.errors import Unavailable

router = APIRouter(prefix="/system", tags=["system"], responses=ERROR_RESPONSES)


def running_server() -> uvicorn.Server | None:
    """The uvicorn server of ``parlarr serve``: it installs its exit handler for SIGTERM."""
    owner = getattr(signal.getsignal(signal.SIGTERM), "__self__", None)
    return owner if isinstance(owner, uvicorn.Server) else None


async def _shut_down(server: uvicorn.Server) -> None:
    await ws.hub.shutdown(restart=True)
    server.should_exit = True


@router.post("/restart", status_code=202, response_class=Response)
async def restart_system(request: Request, background: BackgroundTasks) -> Response:
    """Restart: graceful shutdown, then re-execute the process (202 Accepted)."""
    server = running_server()
    if server is None:
        raise Unavailable(f"restart works only in a server started with '{APP_NAME.lower()} serve'")
    request.app.state.restart_requested = True
    background.add_task(_shut_down, server)
    return Response(status_code=202)


def exec_self() -> None:
    """Replace this process with a new one (called by the lifespan after shutdown)."""
    os.execv(sys.executable, [sys.executable, "-m", "parlarr", *sys.argv[1:]])  # noqa: S606

"""WebSocket hub at ``{urlBase}/api/v1/ws`` (02-contracts.md section 14).

Every client receives every bus event as ``{"type", "data"}``. Auth failures are reported after
the upgrade with close codes (browsers cannot read handshake status codes): 4401 for a missing
or wrong key, 4403 while setup is required.
"""

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from parlarr import __version__
from parlarr.api import auth
from parlarr.api.deps import auth_state, general_settings, limiter
from parlarr.core import events
from parlarr.core.errors import ParlarrError

router = APIRouter()

CLOSE_UNAUTHORIZED = 4401
CLOSE_SETUP_REQUIRED = 4403
CLOSE_GOING_AWAY = 1001


class Hub:
    """Open sockets (with their send locks), so shutdown and key changes can reach them."""

    def __init__(self) -> None:
        self.clients: dict[WebSocket, asyncio.Lock] = {}
        self._drained: asyncio.Event | None = None

    def remove(self, websocket: WebSocket) -> None:
        self.clients.pop(websocket, None)
        if not self.clients and self._drained is not None:
            self._drained.set()

    async def shutdown(self, *, restart: bool = False, timeout: float = 1.0) -> None:
        """Publish ``system.shutdown``; each client forwards it and closes with 1001."""
        if not self.clients:
            return
        self._drained = asyncio.Event()  # created here: the hub outlives event loops in tests
        events.bus.publish(events.EventType.SYSTEM_SHUTDOWN, events.SystemShutdown(restart=restart))
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(timeout):
                await self._drained.wait()
        self._drained = None

    async def revoke(self) -> None:
        """Close every socket with 4401: they were opened with an API key that was replaced."""
        for websocket, send_lock in list(self.clients.items()):
            async with send_lock:
                with contextlib.suppress(RuntimeError, OSError):  # already closing
                    await websocket.close(CLOSE_UNAUTHORIZED)


hub = Hub()


def _message(type_: str, data: dict[str, Any]) -> str:
    return json.dumps({"type": type_, "data": data})


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    state = auth_state(websocket)
    if state.setup_required:
        await websocket.close(CLOSE_SETUP_REQUIRED)
        return
    key = websocket.query_params.get("apikey") or websocket.headers.get("x-api-key")
    try:
        ip = auth.client_ip(websocket, general_settings())
        auth.check_api_key(state, limiter(websocket), ip, key)
    except ParlarrError:
        await websocket.close(CLOSE_UNAUTHORIZED)
        return

    subscription = events.bus.subscribe()
    send_lock = asyncio.Lock()
    hub.clients[websocket] = send_lock

    async def send(text: str) -> None:
        async with send_lock:
            await websocket.send_text(text)

    async def forward() -> None:
        async for item in subscription:
            if isinstance(item, events.Resync):
                await send(_message("resync", {"dropped": item.dropped}))
                continue
            await send(_message(item.type, item.data))
            if item.type == events.EventType.SYSTEM_SHUTDOWN:
                await websocket.close(CLOSE_GOING_AWAY)
                return

    async def receive() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            with contextlib.suppress(ValueError, AttributeError, TypeError):
                if json.loads(message.get("text") or "").get("type") == "ping":
                    await send(_message("pong", {}))

    hello = {
        "version": __version__,
        "serverTime": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "instanceName": general_settings().instance_name,
    }
    try:
        await send(_message("hello", hello))
        async with asyncio.TaskGroup() as group:
            # Whichever side finishes first (client gone, or shutdown sent) stops the other.
            forward_task = group.create_task(forward())
            receive_task = group.create_task(receive())
            forward_task.add_done_callback(lambda _: receive_task.cancel())
            receive_task.add_done_callback(lambda _: forward_task.cancel())
    except* WebSocketDisconnect, RuntimeError, OSError:
        pass  # the client went away while we were sending
    finally:
        subscription.close()
        hub.remove(websocket)

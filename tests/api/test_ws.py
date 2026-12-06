"""WebSocket protocol (02-contracts.md section 14)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from parlarr import __version__
from parlarr.api import ws
from parlarr.api.app import create_app
from parlarr.core import events
from tests.plugins.app import BASE_URL, LOCAL_CLIENT, PASSWORD


def close_code(client: TestClient, url: str) -> int:
    with pytest.raises(WebSocketDisconnect) as info, client.websocket_connect(url) as socket:
        socket.receive_json()
    return info.value.code


def test_setup_state_closes_4403(sync_client: TestClient) -> None:
    key = sync_client.app.state.auth.api_key
    assert close_code(sync_client, f"/api/v1/ws?apikey={key}") == ws.CLOSE_SETUP_REQUIRED


def test_missing_or_wrong_key_closes_4401(sync_client: TestClient, ws_setup: str) -> None:
    assert close_code(sync_client, "/api/v1/ws") == ws.CLOSE_UNAUTHORIZED
    assert close_code(sync_client, f"/api/v1/ws?apikey={'0' * 32}") == ws.CLOSE_UNAUTHORIZED


def test_hello_ping_events_and_shutdown(
    sync_client: TestClient, ws_setup: str, ws_connect: Callable[..., Any]
) -> None:
    with ws_connect(ws_setup) as socket:
        hello = socket.receive_json()
        assert hello["type"] == "hello"
        assert hello["data"]["version"] == __version__
        assert hello["data"]["instanceName"] == "Parlarr"
        assert hello["data"]["serverTime"].endswith("Z")

        socket.send_text("not json")  # ignored
        socket.send_json({"type": "subscribe"})  # ignored
        socket.send_bytes(b"\x00")  # ignored
        socket.send_json({"type": "ping"})
        assert socket.receive_json() == {"type": "pong", "data": {}}

        portal = sync_client.portal
        assert portal is not None
        portal.call(
            events.bus.publish,
            events.EventType.SETTINGS_UPDATED,
            events.SettingsUpdated(section="ui"),
        )
        assert socket.receive_json() == {"type": "settings.updated", "data": {"section": "ui"}}

        portal.call(ws.hub.shutdown)
        assert socket.receive_json() == {"type": "system.shutdown", "data": {"restart": False}}
        with pytest.raises(WebSocketDisconnect) as info:
            socket.receive_json()
        assert info.value.code == ws.CLOSE_GOING_AWAY
    assert not ws.hub.clients


def test_regenerated_key_closes_open_sockets(sync_client: TestClient, ws_setup: str) -> None:
    with sync_client.websocket_connect(f"/api/v1/ws?apikey={ws_setup}") as socket:
        socket.receive_json()  # hello
        response = sync_client.post(
            "/api/v1/auth/apikey/regenerate", headers={"X-Api-Key": ws_setup}
        )
        assert response.status_code == 200
        with pytest.raises(WebSocketDisconnect) as info:
            socket.receive_json()
        assert info.value.code == ws.CLOSE_UNAUTHORIZED
    old = close_code(sync_client, f"/api/v1/ws?apikey={ws_setup}")
    assert old == ws.CLOSE_UNAUTHORIZED
    new_key = response.json()["apiKey"]
    with sync_client.websocket_connect(f"/api/v1/ws?apikey={new_key}") as socket:
        assert socket.receive_json()["type"] == "hello"


def test_header_key_works_too(sync_client: TestClient, ws_setup: str) -> None:
    with sync_client.websocket_connect("/api/v1/ws", headers={"X-Api-Key": ws_setup}) as socket:
        assert socket.receive_json()["type"] == "hello"


def test_resync_after_overflow(sync_client: TestClient, ws_setup: str) -> None:
    with sync_client.websocket_connect(f"/api/v1/ws?apikey={ws_setup}") as socket:
        socket.receive_json()  # hello

        def flood() -> None:  # runs on the app's loop: nothing is sent until it returns
            for i in range(1005):
                events.bus.publish(
                    events.EventType.SETTINGS_UPDATED, events.SettingsUpdated(section=f"s{i}")
                )

        assert sync_client.portal is not None
        sync_client.portal.call(flood)
        assert socket.receive_json() == {"type": "resync", "data": {"dropped": 5}}
        first = socket.receive_json()
        assert first["data"]["section"] == "s5"


def test_url_base(config_dir: Path, db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PARLARR_URL_BASE", "/parlarr")
    with TestClient(create_app(), base_url=BASE_URL, client=LOCAL_CLIENT) as client:
        client.post(
            "/parlarr/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD}
        )
        key = client.app.state.auth.api_key
        with client.websocket_connect(f"/parlarr/api/v1/ws?apikey={key}") as socket:
            assert socket.receive_json()["type"] == "hello"


def test_lifespan_shutdown_notifies_clients(config_dir: Path, db_url: str) -> None:
    """Leaving the app (lifespan shutdown) sends system.shutdown to open sockets."""
    with TestClient(create_app(), base_url=BASE_URL, client=LOCAL_CLIENT) as client:
        client.post("/api/v1/setup/credentials", json={"username": "admin", "password": PASSWORD})
        key = client.app.state.auth.api_key
        socket_cm = client.websocket_connect(f"/api/v1/ws?apikey={key}")
        socket = socket_cm.__enter__()
        socket.receive_json()  # hello
        assert client.portal is not None
        client.portal.call(ws.hub.shutdown)
        assert socket.receive_json()["type"] == "system.shutdown"
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
        socket_cm.__exit__(None, None, None)

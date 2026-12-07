"""``POST /api/v1/settings/translation/models``: the provider's model list for the model pickers
(issue #11), against the served LLM mocks (no network)."""

from __future__ import annotations

import socket
from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api.routes import translation_models
from tests.mocks.llm_responder import LlmMockServer
from tests.plugins.app import SetupDone, make_client
from tests.plugins.jobs import put_settings
from tests.plugins.llm import ANTHROPIC_KEY, OPENAI_KEY

pytestmark = pytest.mark.anyio

URL = "/api/v1/settings/translation/models"


@pytest.fixture
async def client(app: FastAPI, setup_done: SetupDone) -> AsyncIterator[httpx2.AsyncClient]:
    translation_models._cache.clear()
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http
    translation_models._cache.clear()


def anthropic_body(url: str, key: str | None = ANTHROPIC_KEY) -> dict[str, Any]:
    return {"anthropic": {"apiKey": key, "baseUrl": url}}


def models_page(*models: dict[str, Any]) -> dict[str, Any]:
    data = [{"type": "model", "display_name": m["id"]} | m for m in models]
    return {"data": data, "has_more": False, "first_id": None, "last_id": None}


async def test_model_list_needs_the_api_key(app: FastAPI, setup_done: SetupDone) -> None:
    async with make_client(app) as anon:
        response = await anon.post(URL, params={"provider": "anthropic"}, json={})
    assert response.status_code == 401


async def test_anthropic_models_newest_first_with_lifecycle_and_no_key(
    client: httpx2.AsyncClient, anthropic_mock: LlmMockServer, anthropic_url: str
) -> None:
    page = models_page(
        {"id": "claude-old-1", "created_at": "2025-01-01T00:00:00Z", "lifecycle": "deprecated",
         "retires_at": "2027-01-15T00:00:00Z", "line": "sonnet"},
        {"id": "claude-new-2", "created_at": "2026-06-01T00:00:00Z", "lifecycle": "active",
         "line": "sonnet"},
    )  # fmt: skip
    anthropic_mock.fail("GET /v1/models", status=200, body=page)
    response = await client.post(
        URL, params={"provider": "anthropic"}, json=anthropic_body(anthropic_url)
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert [m["id"] for m in data["models"]] == ["claude-new-2", "claude-old-1"]
    assert data["models"][1]["lifecycle"] == "deprecated"
    assert data["models"][1]["retiresAt"].startswith("2027-01-15")
    assert data["provider"] == "anthropic" and data["local"] is False
    assert ANTHROPIC_KEY not in response.text


async def test_openai_compatible_models_on_a_local_server(
    client: httpx2.AsyncClient, openai_mock: LlmMockServer, openai_url: str
) -> None:
    openai_mock.fail(
        "GET /v1/models", status=200, body={"data": [{"id": "zeta-7b"}, {"id": "alpha-3b"}]}
    )
    body = {"openaiCompatible": {"baseUrl": f"{openai_url}/v1", "apiKey": OPENAI_KEY}}
    response = await client.post(URL, params={"provider": "openai_compatible"}, json=body)
    assert response.status_code == 200, response.text
    assert [m["id"] for m in response.json()["models"]] == ["alpha-3b", "zeta-7b"]
    assert response.json()["local"] is True  # the mock listens on loopback
    assert openai_mock.calls[0].headers["authorization"] == f"Bearer {OPENAI_KEY}"


async def test_stored_key_is_used_and_lists_are_cached_until_refresh(
    client: httpx2.AsyncClient, anthropic_mock: LlmMockServer, anthropic_url: str
) -> None:
    await put_settings(
        "translation", anthropic={"api_key": ANTHROPIC_KEY, "base_url": anthropic_url}
    )
    body = anthropic_body(anthropic_url, key=None)  # the browser never has the stored key
    first = await client.post(URL, params={"provider": "anthropic"}, json=body)
    again = await client.post(URL, params={"provider": "anthropic"}, json=body)
    assert first.status_code == again.status_code == 200, first.text
    assert first.json() == again.json()
    assert len(anthropic_mock.calls_to("GET", "/v1/models")) == 1
    refreshed = await client.post(
        URL, params={"provider": "anthropic", "refresh": "true"}, json=body
    )
    assert refreshed.status_code == 200
    assert len(anthropic_mock.calls_to("GET", "/v1/models")) == 2


async def test_rejected_key_is_an_upstream_error_without_the_key(
    client: httpx2.AsyncClient, anthropic_mock: LlmMockServer, anthropic_url: str
) -> None:
    response = await client.post(
        URL, params={"provider": "anthropic"}, json=anthropic_body(anthropic_url, "sk-wrong-key")
    )
    assert response.status_code == 502
    assert response.json()["code"] == "upstream_error"
    assert "HTTP 401" in response.json()["message"] and "sk-wrong-key" not in response.text


async def test_an_upstream_error_that_echoes_the_typed_key_is_redacted(
    client: httpx2.AsyncClient, anthropic_mock: LlmMockServer, anthropic_url: str
) -> None:
    key = "sk-typed-secret-0123456789"
    error = {"type": "authentication_error", "message": f"invalid x-api-key {key}"}
    anthropic_mock.fail("GET /v1/models", status=401, body={"type": "error", "error": error})
    response = await client.post(
        URL, params={"provider": "anthropic"}, json=anthropic_body(anthropic_url, key)
    )
    assert response.status_code == 502
    assert key not in response.text and "***" in response.json()["message"]


async def test_a_changed_base_url_never_takes_the_stored_key(
    client: httpx2.AsyncClient, anthropic_mock: LlmMockServer, anthropic_url: str
) -> None:
    await put_settings(
        "translation", anthropic={"api_key": ANTHROPIC_KEY, "base_url": anthropic_url}
    )
    body = anthropic_body("https://models.example.invalid", key=None)
    response = await client.post(URL, params={"provider": "anthropic"}, json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    [detail] = response.json()["details"]
    assert (detail["type"], detail["loc"]) == ("secret_required", ["body", "anthropic", "apiKey"])
    assert anthropic_mock.calls == []


async def test_unreachable_provider_is_a_clear_error(client: httpx2.AsyncClient) -> None:
    with socket.socket() as probe:  # a port nothing listens on
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    body = {"openaiCompatible": {"baseUrl": f"http://127.0.0.1:{port}/v1"}}
    response = await client.post(URL, params={"provider": "openai_compatible"}, json=body)
    assert response.status_code == 502
    assert response.json()["message"].startswith(
        "the model list could not be fetched: connection failed"
    )


async def test_provider_without_settings_is_a_bad_request(client: httpx2.AsyncClient) -> None:
    response = await client.post(URL, params={"provider": "openai_compatible"}, json={})
    assert response.status_code == 400
    assert response.json()["code"] == "provider_not_configured"


async def test_unknown_provider_is_rejected(client: httpx2.AsyncClient) -> None:
    response = await client.post(URL, params={"provider": "other"}, json={})
    assert response.status_code == 422

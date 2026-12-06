"""The LLM mocks' translation gate (issue #157): hold a given translate batch until the test
releases it, through the Python API and the ``/__mock/gate`` control route, across restarts."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest

from parlarr.translate.fusion import FUSION_SCHEMA
from parlarr.translate.schema import TRANSLATION_SCHEMA
from tests.helpers import wait_for
from tests.mocks import llm_anthropic, llm_openai
from tests.mocks.llm_responder import LlmMockServer
from tests.mocks.server import serve

pytestmark = pytest.mark.anyio

KEY = "sk-ant-test"
HEADERS = {"x-api-key": KEY, "anthropic-version": llm_anthropic.API_VERSION}


@pytest.fixture
def served() -> Iterator[tuple[LlmMockServer, str]]:
    mock = llm_anthropic.create_app(api_key=KEY)
    with serve(mock) as url:
        yield mock, url
        mock.reset()  # opens the gate, so no held request keeps the server from stopping


def batch(i: int, schema: dict[str, Any] = TRANSLATION_SCHEMA) -> dict[str, Any]:
    cue = {"i": i, "subtitle": "x", "whisper": "x"} if schema is FUSION_SCHEMA else {"i": i}
    user = f"Translate:\n[\n{json.dumps(cue | {'text': f'cue {i}'})}\n]"
    return {
        "model": llm_anthropic.MODEL_ID,
        "max_tokens": 1000,
        "system": [{"type": "text", "text": "Invented system prompt."}],
        "messages": [{"role": "user", "content": user}],
        "output_config": {"format": {"type": "json_schema", "schema": schema}},
    }


async def until(predicate: Any) -> None:
    await anyio.to_thread.run_sync(lambda: wait_for(predicate))


async def gate(client: httpx2.AsyncClient, url: str, **body: Any) -> dict[str, Any]:
    response = await (
        client.post(f"{url}/__mock/gate", json=body) if body else client.get(f"{url}/__mock/gate")
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def test_gate_is_off_by_default(served: tuple[LlmMockServer, str]) -> None:
    mock, url = served
    async with httpx2.AsyncClient(timeout=10) as client:
        assert await gate(client, url) == {"answer": None, "held": 0}
        for i in range(3):
            response = await client.post(f"{url}/v1/messages", json=batch(i), headers=HEADERS)
            assert response.status_code == 200
    assert mock.gate is None


async def test_gate_holds_the_batch_after_the_answered_ones_until_released(
    served: tuple[LlmMockServer, str],
) -> None:
    mock, url = served
    async with httpx2.AsyncClient(timeout=10) as client:
        assert await gate(client, url, answer=1) == {"answer": 1, "held": 0}
        first = await client.post(f"{url}/v1/messages", json=batch(0), headers=HEADERS)
        assert first.status_code == 200
        second = asyncio.ensure_future(
            client.post(f"{url}/v1/messages", json=batch(5), headers=HEADERS)
        )
        await until(lambda: mock.held == 1)
        assert await gate(client, url) == {"answer": 0, "held": 1}
        assert not second.done()
        # Fusion requests and the control routes are never held.
        fusion = await client.post(
            f"{url}/v1/messages", json=batch(0, FUSION_SCHEMA), headers=HEADERS
        )
        assert fusion.status_code == 200
        assert await gate(client, url, answer=1) == {"answer": 1, "held": 1}
        response = await second
        assert response.status_code == 200
        assert '"i": 5' in response.json()["content"][0]["text"]
        assert await gate(client, url) == {"answer": 0, "held": 0}
        # Opening the gate lets everything through again.
        third = asyncio.ensure_future(
            client.post(f"{url}/v1/messages", json=batch(10), headers=HEADERS)
        )
        await until(lambda: mock.held == 1)
        await gate(client, url, answer=None)
        assert (await third).status_code == 200


async def test_a_held_request_whose_client_left_uses_up_nothing(
    served: tuple[LlmMockServer, str],
) -> None:
    mock, url = served
    mock.set_gate(0)
    async with httpx2.AsyncClient(timeout=10) as client:
        held = asyncio.ensure_future(
            client.post(f"{url}/v1/messages", json=batch(0), headers=HEADERS)
        )
        await until(lambda: mock.held == 1)
        held.cancel()
    await until(lambda: mock.held == 0)
    mock.set_gate(1)
    async with httpx2.AsyncClient(timeout=10) as client:
        response = await client.post(f"{url}/v1/messages", json=batch(0), headers=HEADERS)
    assert response.status_code == 200
    assert mock.gate == 0
    assert mock.models == [llm_anthropic.MODEL_ID]  # only the answered request


async def test_gate_survives_a_restart_and_reset_clears_it(tmp_path: Path) -> None:
    path = tmp_path / "anthropic-gate.json"
    before = llm_anthropic.create_app(api_key=KEY)
    before.persist_gate(path)
    before.set_gate(2)
    after = llm_anthropic.create_app(api_key=KEY)  # what the restarted demo builds
    after.persist_gate(path)
    assert after.gate == 2
    with serve(after) as url:
        async with httpx2.AsyncClient(timeout=10) as client:
            await client.post(f"{url}/v1/messages", json=batch(0), headers=HEADERS)
            assert after.gate == 1
            again = llm_anthropic.create_app(api_key=KEY)
            again.persist_gate(path)
            assert again.gate == 1
            assert (await client.post(f"{url}/__mock/reset")).status_code == 200
    assert after.gate is None
    assert not path.exists()
    fresh = llm_anthropic.create_app(api_key=KEY)
    fresh.persist_gate(path)
    assert fresh.gate is None


@pytest.mark.parametrize("answer", [-1, 1.5, "2", True])
async def test_gate_rejects_an_invalid_answer(
    served: tuple[LlmMockServer, str], answer: object
) -> None:
    mock, url = served
    async with httpx2.AsyncClient(timeout=10) as client:
        response = await client.post(f"{url}/__mock/gate", json={"answer": answer})
    assert response.status_code == 400
    assert mock.gate is None


async def test_openai_mock_has_the_same_gate() -> None:
    mock = llm_openai.create_app(api_key="sk-test-openai")
    body = {
        "model": llm_openai.MODEL_ID,
        "messages": [{"role": "user", "content": '[\n{"i": 0, "text": "cue"}\n]'}],
    }
    headers = {"authorization": "Bearer sk-test-openai"}
    mock.set_gate(0)
    with serve(mock) as url:
        async with httpx2.AsyncClient(timeout=10) as client:
            held = asyncio.ensure_future(
                client.post(f"{url}/v1/chat/completions", json=body, headers=headers)
            )
            await until(lambda: mock.held == 1)
            mock.set_gate(None)
            assert (await held).status_code == 200

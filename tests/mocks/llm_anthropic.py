"""Mock Anthropic Messages API (docs/design/04-testing.md section 8.4); the SDK's ``base_url`` is
the served URL.

Authentication: ``x-api-key`` or ``Authorization: Bearer <key>`` (what the SDK 2.x sends).
Parlarr asks for structured output with JSON outputs, so the request shape the mock accepts is:
``system`` as a list of text blocks (``cache_control: {"type": "ephemeral"}`` on the block),
one user message, ``output_config: {"format": {"type": "json_schema", "schema": ...}}``, no
``temperature`` (API version 2026-10-21 rejects sampling parameters) and no forced
``tool_choice`` (current models reject it). The answer is ``content: [{"type": "text", "text":
"<json>"}]`` with ``stop_reason: "end_turn"``; the truncation knob answers ``"max_tokens"`` with
the JSON cut off inside the cue after the kept prefix.
"""

from __future__ import annotations

import json
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from tests.mocks.llm_responder import FUSION, TRANSLATION, LlmMockServer

MODEL_ID = "claude-test-model"
REVIEW_MODEL_ID = "claude-test-review"  # the tests' review model; listed like a real one
API_VERSION = "2026-10-21"
_ERROR_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    429: "rate_limit_error",
    529: "overloaded_error",
}


def _error_body(status: int, message: str) -> dict[str, Any]:
    kind = _ERROR_TYPES.get(status, "api_error")
    return {"type": "error", "error": {"type": kind, "message": message}}


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(_error_body(status, message), status)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block["text"] for block in content if block.get("type") == "text")


def create_app(*, api_key: str = "sk-ant-test") -> LlmMockServer:
    counter = {"messages": 0}

    def check_headers(request: Request) -> JSONResponse | None:
        # SDK 2.x sends the key as a bearer token; older clients use x-api-key.
        keys = (request.headers.get("x-api-key"), request.headers.get("authorization"))
        if keys[0] != api_key and keys[1] != f"Bearer {api_key}":
            return _error(401, "invalid x-api-key")
        if not request.headers.get("anthropic-version"):
            return _error(400, "anthropic-version header is required")
        return None

    async def messages(request: Request) -> JSONResponse:
        if (failure := check_headers(request)) is not None:
            return failure
        try:
            body = json.loads(await request.body())
            model, max_tokens, turns = body["model"], body["max_tokens"], body["messages"]
        except ValueError, KeyError, TypeError:
            return _error(400, "model, max_tokens and messages are required")
        if not isinstance(max_tokens, int) or not turns:
            return _error(400, "max_tokens must be an integer and messages non-empty")
        if request.headers["anthropic-version"] == API_VERSION:
            for name in ("temperature", "top_p", "top_k"):
                if name in body:
                    return _error(400, f"{name}: Extra inputs are not permitted")
        if (body.get("tool_choice") or {}).get("type") in ("any", "tool"):
            return _error(
                400, 'tool_choice: type "tool" and "any" are not supported for this model.'
            )
        output_format = (body.get("output_config") or {}).get("format") or {}
        if output_format.get("type") != "json_schema" or "schema" not in output_format:
            return _error(400, "this mock answers only output_config.format json_schema requests")
        blocks = body.get("system") or []
        system = _text(blocks)
        cached = isinstance(blocks, list) and any("cache_control" in b for b in blocks)
        user = _text(turns[-1]["content"])
        # The structured-output format carries no schema name: a cue item without "tokens" is
        # the fusion schema.
        items = output_format["schema"].get("properties", {}).get("cues", {}).get("items", {})
        schema = TRANSLATION if "tokens" in items.get("properties", {}) else FUSION
        if schema == TRANSLATION and not await mock.pass_gate(request):
            return _error(500, "the client disconnected while the gate held the request")
        mock.models.append(model)
        data = mock.answer(schema, system, user)
        text = json.dumps(data, ensure_ascii=False)
        if mock.truncated:
            text = text[:-2] + ', {"i": 9999, "tokens": ["cut'  # cut off inside the next cue
        system_tokens = len(system) // 4
        cache_write = system_tokens if cached and system not in mock.cached_systems else 0
        cache_read = system_tokens if cached and system in mock.cached_systems else 0
        if cached:
            mock.cached_systems.add(system)
        counter["messages"] += 1
        return JSONResponse(
            {
                "id": f"msg_mock_{counter['messages']}",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": text}],
                "stop_reason": "max_tokens" if mock.truncated else "end_turn",
                "stop_sequence": None,
                "usage": {
                    "input_tokens": max(1, len(user) // 4),
                    "output_tokens": len(text) // 4,
                    "cache_creation_input_tokens": cache_write,
                    "cache_read_input_tokens": cache_read,
                },
            }
        )

    async def count_tokens(request: Request) -> JSONResponse:
        if (failure := check_headers(request)) is not None:
            return failure
        return JSONResponse({"input_tokens": len(await request.body()) // 4})

    async def models(request: Request) -> JSONResponse:
        if (failure := check_headers(request)) is not None:
            return failure
        names = ((MODEL_ID, "Claude Test Model"), (REVIEW_MODEL_ID, "Claude Test Review"))
        data = [
            {"type": "model", "id": i, "display_name": n, "created_at": "2026-01-01T00:00:00Z"}
            for i, n in names
        ]
        return JSONResponse(
            {"data": data, "has_more": False, "first_id": MODEL_ID, "last_id": REVIEW_MODEL_ID}
        )

    app = Starlette(
        routes=[
            Route("/v1/messages", messages, methods=["POST"]),
            Route("/v1/messages/count_tokens", count_tokens, methods=["POST"]),
            Route("/v1/models", models, methods=["GET"]),
        ]
    )
    mock = LlmMockServer(app, error_body=_error_body)
    return mock

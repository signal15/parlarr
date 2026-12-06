"""Mock OpenAI-compatible chat completions API (docs/design/04-testing.md section 8.3).

The client's ``base_url`` is ``{url}/v1``.
"""

from __future__ import annotations

import json
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from tests.mocks.llm_responder import TRANSLATION, LlmMockServer

MODEL_ID = "test-chat-model"
ALL_MODES = ("json_schema", "tools", "prompt")


def _error(status: int, message: str, kind: str, param: str | None = None) -> JSONResponse:
    body = {"error": {"message": message, "type": kind, "param": param, "code": None}}
    return JSONResponse(body, status)


def _error_body(status: int, message: str) -> dict[str, Any]:
    if status == 429:
        return {"error": {"message": "Rate limit reached", "type": "rate_limit_error"}}
    kind = "server_error" if status >= 500 else "invalid_request_error"
    return {"error": {"message": message, "type": kind}}


def create_app(
    *, api_key: str = "sk-test-openai", supported_modes: tuple[str, ...] = ALL_MODES
) -> LlmMockServer:
    def authorized(request: Request) -> bool:
        return request.headers.get("authorization") == f"Bearer {api_key}"

    async def chat(request: Request) -> JSONResponse:
        if not authorized(request):
            return _error(401, "Incorrect API key provided.", "invalid_request_error")
        raw = await request.body()
        try:
            body = json.loads(raw)
            model, messages = body["model"], body["messages"]
        except ValueError, KeyError, TypeError:
            return _error(400, "model and messages are required", "invalid_request_error")
        response_format = body.get("response_format") or {}
        if response_format.get("type") == "json_schema":
            mode, schema_name = "json_schema", response_format["json_schema"]["name"]
        elif body.get("tools"):
            mode, schema_name = "tools", body["tools"][0]["function"]["name"]
        else:
            mode, schema_name = "prompt", TRANSLATION
        if mode not in supported_modes:
            return _error(
                400, f"{mode} is not supported", "invalid_request_error", "response_format"
            )
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if schema_name == TRANSLATION and not await mock.pass_gate(request):
            return _error(500, "client left while the gate held the request", "server_error")
        mock.models.append(model)
        answer = json.dumps(mock.answer(schema_name, system, user), ensure_ascii=False)
        message: dict[str, Any] = {"role": "assistant", "content": answer}
        finish = "stop"
        if mode == "tools":
            function = {"name": schema_name, "arguments": answer}
            call = {"id": "call_mock_1", "type": "function", "function": function}
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
            finish = "tool_calls"
        elif mode == "prompt":
            message["content"] = f"Here you go:\n```json\n{answer}\n```"
        if mock.truncated:
            finish = "length"
        usage = {
            "prompt_tokens": len(raw) // 4,
            "completion_tokens": len(answer) // 4,
            "total_tokens": len(raw) // 4 + len(answer) // 4,
            "prompt_tokens_details": {"cached_tokens": 0},
        }
        return JSONResponse(
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "created": 0,
                "model": model,
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": usage,
            }
        )

    async def models(request: Request) -> JSONResponse:
        if not authorized(request):
            return _error(401, "Incorrect API key provided.", "invalid_request_error")
        return JSONResponse({"object": "list", "data": [{"id": MODEL_ID, "object": "model"}]})

    app = Starlette(
        routes=[
            Route("/v1/chat/completions", chat, methods=["POST"]),
            Route("/v1/models", models, methods=["GET"]),
        ]
    )
    mock = LlmMockServer(app, error_body=_error_body)
    return mock

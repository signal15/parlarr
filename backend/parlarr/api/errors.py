"""Error shape and code table (01-architecture.md section 10)."""

import logging
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from parlarr.core.errors import ParlarrError, RateLimited
from parlarr.core.http import BlockedDestinationError
from parlarr.core.logging import request_id_var
from parlarr.core.paths import PathNotAllowedError
from parlarr.core.redact import redact

log = logging.getLogger(__name__)

RETRY_AFTER_S = 300
_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    429: "rate_limited",
    502: "upstream_error",
    503: "unavailable",
}


def error_response(
    status: int,
    code: str,
    message: str,
    details: Any = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = {
        "code": code,
        "message": redact(message),
        "details": details,
        "requestId": request_id_var.get(),
    }
    return JSONResponse(body, status_code=status, headers=headers)


def validation_details(errors: Any, prefix: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """``{loc, msg, type}`` only: Pydantic's ``input`` and ``ctx`` may echo secrets."""
    return [
        {"loc": [*prefix, *e["loc"]], "msg": redact(str(e["msg"])), "type": e["type"]}
        for e in errors
    ]


async def _parlarr_error(request: Request, exc: Exception) -> JSONResponse:
    err = cast(ParlarrError, exc)
    headers = dict(err.headers or {})
    if isinstance(err, RateLimited):
        headers.setdefault("Retry-After", str(RETRY_AFTER_S))
    return error_response(err.status, err.code, err.message, err.details, headers or None)


async def _request_validation(request: Request, exc: Exception) -> JSONResponse:
    details = validation_details(cast(RequestValidationError, exc).errors())
    return error_response(422, "validation_error", "Request validation failed", details)


async def _model_validation(request: Request, exc: Exception) -> JSONResponse:
    details = validation_details(cast(ValidationError, exc).errors(), ("body",))
    return error_response(422, "validation_error", "Validation failed", details)


async def _http_exception(request: Request, exc: Exception) -> JSONResponse:
    err = cast(HTTPException, exc)
    status = err.status_code
    code = _CODES.get(status, "bad_request" if status < 500 else "internal_error")
    message = err.detail if isinstance(err.detail, str) else HTTPStatus(status).phrase
    return error_response(status, code, message, headers=err.headers)


async def _path_not_allowed(request: Request, exc: Exception) -> JSONResponse:
    # Never echo the path: it may belong to someone else's request (brief section 4).
    return error_response(403, "path_not_allowed", "The path is outside the library roots")


async def _blocked_destination(request: Request, exc: Exception) -> JSONResponse:
    return error_response(422, "blocked_destination", str(exc))


def install(app: FastAPI) -> None:
    app.add_exception_handler(ParlarrError, _parlarr_error)
    app.add_exception_handler(RequestValidationError, _request_validation)
    app.add_exception_handler(ValidationError, _model_validation)
    app.add_exception_handler(HTTPException, _http_exception)
    app.add_exception_handler(PathNotAllowedError, _path_not_allowed)
    app.add_exception_handler(BlockedDestinationError, _blocked_destination)


def internal_error() -> JSONResponse:
    """The generic 500 body; details are logged with the request id, never returned."""
    return error_response(500, "internal_error", "Internal server error")

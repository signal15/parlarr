"""Application errors; ``api/errors.py`` renders them as the error shape of
01-architecture.md section 10."""

from typing import Any, ClassVar


class ParlarrError(Exception):
    code: ClassVar[str] = "internal_error"
    status: ClassVar[int] = 500
    retryable: ClassVar[bool] = False

    def __init__(
        self,
        message: str,
        *,
        details: Any = None,
        code: str | None = None,
        headers: dict[str, str] | None = None,  # extra response headers (WWW-Authenticate)
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        self.headers = headers
        if code is not None:
            self.code = code  # type: ignore[misc]  # per-instance override of the class code


class BadRequest(ParlarrError):
    code = "bad_request"
    status = 400


class Unauthorized(ParlarrError):
    code = "unauthorized"
    status = 401


class Forbidden(ParlarrError):
    code = "forbidden"
    status = 403


class SetupRequired(ParlarrError):
    code = "setup_required"
    status = 403


class NotFound(ParlarrError):
    code = "not_found"
    status = 404


class Conflict(ParlarrError):
    code = "conflict"
    status = 409


class ValidationFailed(ParlarrError):
    code = "validation_error"
    status = 422


class RateLimited(ParlarrError):
    code = "rate_limited"
    status = 429


class UpstreamError(ParlarrError):
    code = "upstream_error"
    status = 502
    retryable = True


class Unavailable(ParlarrError):
    code = "unavailable"
    status = 503

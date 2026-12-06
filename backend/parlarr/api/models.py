"""API models shared by several areas; area models live in their route module."""

from typing import Annotated, Any, Literal

from fastapi import Path
from pydantic import Field

from parlarr.core.models import CamelModel

# Database ids are signed 64-bit integers: a larger value would overflow the driver (a 500), so
# it is rejected as a 422 at the boundary (SEC-20).
MAX_DB_ID = 2**63 - 1
DbId = Annotated[int, Field(ge=1, le=MAX_DB_ID)]
PathId = Annotated[int, Path(ge=1, le=MAX_DB_ID)]


class Page[T](CamelModel):
    page: int
    page_size: int
    total_records: int
    records: list[T]


class ErrorDetail(CamelModel):
    loc: list[str | int]
    msg: str
    type: str


class ErrorResponse(CamelModel):
    """Body of every non-2xx JSON response (01-architecture.md section 10)."""

    code: str
    message: str
    details: list[ErrorDetail] | dict[str, Any] | None = None
    request_id: str | None = None


class HealthCheck(CamelModel):
    """One entry of ``GET /api/v1/system/health`` (02-contracts.md section 13.2)."""

    source: str
    type: Literal["ok", "warning", "error"]
    message: str


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (401, 403, 422, 429)
}

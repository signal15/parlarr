"""Result type shared by connection, backend and health checks."""

from pydantic import BaseModel, Field


class CheckResult(BaseModel):
    """Outcome of a connection test or health check."""

    ok: bool
    message: str
    details: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

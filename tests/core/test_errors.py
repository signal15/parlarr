import pytest

from parlarr.core import errors


@pytest.mark.parametrize(
    ("cls", "code", "status"),
    [
        (errors.ParlarrError, "internal_error", 500),
        (errors.BadRequest, "bad_request", 400),
        (errors.Unauthorized, "unauthorized", 401),
        (errors.Forbidden, "forbidden", 403),
        (errors.SetupRequired, "setup_required", 403),
        (errors.NotFound, "not_found", 404),
        (errors.Conflict, "conflict", 409),
        (errors.ValidationFailed, "validation_error", 422),
        (errors.RateLimited, "rate_limited", 429),
        (errors.UpstreamError, "upstream_error", 502),
        (errors.Unavailable, "unavailable", 503),
    ],
)
def test_code_table(cls: type[errors.ParlarrError], code: str, status: int) -> None:
    error = cls("boom", details={"a": 1})
    assert (error.code, error.status, error.message, error.details) == (
        code,
        status,
        "boom",
        {"a": 1},
    )
    assert str(error) == "boom"
    assert error.retryable is (cls is errors.UpstreamError)


def test_code_override_is_per_instance() -> None:
    error = errors.Forbidden("nope", code="path_not_allowed")
    assert error.code == "path_not_allowed"
    assert errors.Forbidden("other").code == "forbidden"

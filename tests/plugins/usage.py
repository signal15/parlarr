"""The anonymous usage ping in tests (brief D22): it never goes towards the collector."""

import pytest


@pytest.fixture(autouse=True)
def _usage_ping_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ping goes to a closed local port, also from the servers some tests start as
    subprocesses (the usage tests fake the transport). Its other variables come from the test,
    never from the developer's shell."""
    monkeypatch.setenv("PARLARR_USAGE_URL", "http://127.0.0.1:9/v1/ping")
    monkeypatch.delenv("PARLARR_ANONYMOUS_USAGE", raising=False)
    monkeypatch.delenv("PARLARR_CONTAINER", raising=False)

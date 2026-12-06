"""Whisper mock fixtures (docs/design/04-testing.md section 5.2)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx2
import pytest

from parlarr.core import http
from tests.mocks import whisper
from tests.mocks.server import serve


@pytest.fixture
def whisper_mock() -> whisper.WhisperMock:
    return whisper.create_app()


@pytest.fixture
def whisper_url(whisper_mock: whisper.WhisperMock) -> Iterator[str]:
    with serve(whisper_mock) as url:
        yield url


@pytest.fixture
def whisper_client(
    monkeypatch: pytest.MonkeyPatch, whisper_mock: whisper.WhisperMock
) -> whisper.WhisperMock:
    """Route every client built by parlarr.core.http.create_client to the in-process mock."""

    def create_client(
        policy: http.OutboundPolicy, *, timeout: Any, headers: Any = None, base_url: Any = None
    ) -> httpx2.AsyncClient:
        transport = httpx2.ASGITransport(app=whisper_mock)
        return httpx2.AsyncClient(
            transport=transport, timeout=timeout, headers=headers, base_url=base_url or ""
        )

    monkeypatch.setattr(http, "create_client", create_client)
    return whisper_mock

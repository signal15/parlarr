"""LLM mock fixtures (docs/design/04-testing.md section 5.2, owner PR-08)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from parlarr.settings.sections.translation import TranslationSettings
from parlarr.translate import base
from parlarr.translate.providers import anthropic, openai_compatible
from tests.mocks import llm_anthropic, llm_openai
from tests.mocks.llm_responder import LlmMockServer
from tests.mocks.server import serve

ANTHROPIC_KEY = "sk-ant-test"
OPENAI_KEY = "sk-test-openai"
TEST_PRICES = [
    {
        "provider": "anthropic",
        "model": "claude-test-model",
        "input_per_mtok_usd": 3.0,
        "output_per_mtok_usd": 15.0,
        "cached_input_per_mtok_usd": 0.3,
        "cache_write_per_mtok_usd": 3.75,
    },
    {
        "provider": "anthropic",
        "model": "claude-test-review",
        "input_per_mtok_usd": 5.0,
        "output_per_mtok_usd": 25.0,
    },
    {
        "provider": "openai_compatible",
        "model": "test-chat-model",
        "input_per_mtok_usd": 1.0,
        "output_per_mtok_usd": 2.0,
    },
]


@pytest.fixture(scope="session")
def _anthropic_served() -> Iterator[tuple[LlmMockServer, str]]:
    mock = llm_anthropic.create_app(api_key=ANTHROPIC_KEY)
    with serve(mock) as url:
        yield mock, url


@pytest.fixture(scope="session")
def _openai_served() -> Iterator[tuple[LlmMockServer, str]]:
    mock = llm_openai.create_app(api_key=OPENAI_KEY)
    with serve(mock) as url:
        yield mock, url


@pytest.fixture
def anthropic_mock(
    monkeypatch: pytest.MonkeyPatch, _anthropic_served: tuple[LlmMockServer, str]
) -> Iterator[LlmMockServer]:
    """The Anthropic mock, served once per session and reset around every test."""
    # The provider remembers models that reject output_config.effort for the process.
    monkeypatch.setattr(anthropic, "_no_effort", set())
    mock = _anthropic_served[0]
    mock.reset()
    yield mock
    mock.reset()


@pytest.fixture
def anthropic_url(
    anthropic_mock: LlmMockServer, _anthropic_served: tuple[LlmMockServer, str]
) -> str:
    return _anthropic_served[1]


@pytest.fixture
def openai_mock(
    monkeypatch: pytest.MonkeyPatch, _openai_served: tuple[LlmMockServer, str]
) -> Iterator[LlmMockServer]:
    """The OpenAI-compatible mock, served once per session and reset around every test."""
    # The provider remembers working modes per (base URL, model) for the process; start clean.
    monkeypatch.setattr(openai_compatible, "_working_mode", {})
    monkeypatch.setattr(openai_compatible, "_quirks", {})
    mock = _openai_served[0]
    mock.reset()
    yield mock
    mock.reset()


@pytest.fixture
def openai_url(openai_mock: LlmMockServer, _openai_served: tuple[LlmMockServer, str]) -> str:
    return _openai_served[1]


@pytest.fixture
def retry_delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Retries do not sleep; the list collects the delays the retry loop asked for."""
    delays: list[float] = []

    async def sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(base, "sleep", sleep)
    monkeypatch.setattr(base, "RETRY_BASE_S", 0.01)
    return delays


@pytest.fixture
def translation_settings(
    anthropic_url: str, openai_url: str, retry_delays: list[float]
) -> TranslationSettings:
    """Settings pointing at both served mocks, with retry backoff near zero."""
    return TranslationSettings.model_validate(
        {
            "anthropic": {"api_key": ANTHROPIC_KEY, "base_url": anthropic_url},
            "openai_compatible": {"api_key": OPENAI_KEY, "base_url": f"{openai_url}/v1"},
            "models": {"translation": {"provider": "anthropic", "model": llm_anthropic.MODEL_ID}},
            "retries": 2,
            "request_timeout_s": 10,
            "price_table": TEST_PRICES,
        }
    )

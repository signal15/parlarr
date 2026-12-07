"""Settings section ``translation`` (docs/design/01-architecture.md section 6.2)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from parlarr.settings.sections import translation
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.translate.prompts import DEFAULT_SYSTEM, DEFAULT_USER


def test_section_constants() -> None:
    assert (translation.NAME, translation.TAB, translation.ORDER) == (
        "translation",
        "translation",
        10,
    )
    assert translation.TITLE == "Translation"
    assert translation.MODEL is TranslationSettings


def test_defaults_match_the_architecture_table() -> None:
    s = TranslationSettings()
    assert s.anthropic.api_key is None and s.anthropic.base_url == "https://api.anthropic.com"
    assert not s.anthropic.allow_link_local
    assert s.openai_compatible.base_url == "" and s.openai_compatible.api_key is None
    assert s.openai_compatible.structured_output == "auto"
    assert s.models.translation.provider == "anthropic"
    assert s.models.translation.model == "claude-haiku-5-5"
    assert s.models.fusion is None and s.models.review is None
    assert (s.temperature, s.max_output_tokens, s.batch_size, s.concurrency) == (0.2, 16000, 40, 2)
    assert (s.request_timeout_s, s.retries, s.repair_attempts, s.context_cues) == (300, 3, 2, 3)
    assert s.reference_mode is False
    assert (s.system_template, s.user_template) == (DEFAULT_SYSTEM, DEFAULT_USER)
    assert {p.model for p in s.price_table} >= {
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
    }


def test_schema_carries_ui_hints_and_write_only_secrets() -> None:
    schema = TranslationSettings.model_json_schema(by_alias=True)
    props = schema["properties"]
    assert props["systemTemplate"]["x-widget"] == "prompt"
    assert props["userTemplate"]["x-widget"] == "prompt"
    assert props["priceTable"]["x-widget"] == "price-table"
    assert props["requestTimeoutS"]["x-unit"] == "s"
    anthropic = schema["$defs"]["AnthropicProviderConfig"]["properties"]
    key = anthropic["apiKey"]["anyOf"][0]
    assert key["writeOnly"] is True and key["format"] == "password"
    assert all("description" in field for field in props.values())


def test_api_keys_are_secret_strings() -> None:
    s = TranslationSettings.model_validate(
        {"anthropic": {"apiKey": "sk-ant-secret"}, "openaiCompatible": {"apiKey": "sk-oa-secret"}}
    )
    dumped = s.model_dump_json()
    assert "sk-ant-secret" not in dumped and "sk-oa-secret" not in dumped
    assert s.anthropic.api_key is not None
    assert s.anthropic.api_key.get_secret_value() == "sk-ant-secret"


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({"batchSize": 4}, id="batch-too-small"),
        pytest.param({"batchSize": 201}, id="batch-too-large"),
        pytest.param({"concurrency": 0}, id="concurrency"),
        pytest.param({"temperature": 2.5}, id="temperature"),
        pytest.param({"requestTimeoutS": 5}, id="timeout"),
        pytest.param({"retries": 11}, id="retries"),
        pytest.param({"repairAttempts": 6}, id="repairs"),
        pytest.param({"contextCues": 11}, id="context"),
        pytest.param({"anthropic": {"baseUrl": "file:///etc/passwd"}}, id="anthropic-url"),
        pytest.param({"openaiCompatible": {"baseUrl": "ollama:11434"}}, id="openai-url"),
        pytest.param({"openaiCompatible": {"structuredOutput": "xml"}}, id="mode"),
        pytest.param(
            {"models": {"translation": {"provider": "other", "model": "m"}}}, id="provider"
        ),
        pytest.param(
            {"models": {"translation": {"provider": "anthropic", "model": ""}}}, id="model"
        ),
        pytest.param(
            {
                "priceTable": [
                    {
                        "provider": "anthropic",
                        "model": "m",
                        "inputPerMtokUsd": -1,
                        "outputPerMtokUsd": 1,
                    }
                ]
            },
            id="negative-price",
        ),
        pytest.param(
            {
                "priceTable": [
                    {
                        "provider": "anthropic",
                        "model": "m",
                        "inputPerMtokUsd": 1,
                        "outputPerMtokUsd": 1,
                        "cacheWritePerMtokUsd": "inf",
                    }
                ]
            },
            id="infinite-price",
        ),
        pytest.param(
            {
                "priceTable": [
                    {
                        "provider": "anthropic",
                        "model": "m",
                        "inputPerMtokUsd": 1,
                        "outputPerMtokUsd": 1,
                        "cachedInputPerMtokUsd": "nan",
                    }
                ]
            },
            id="nan-price",
        ),
    ],
)
def test_invalid_values_are_rejected(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TranslationSettings.model_validate(data)


def test_unknown_keys_from_old_rows_are_ignored() -> None:
    s = TranslationSettings.model_validate({"removedField": 1, "batchSize": 50})
    assert s.batch_size == 50


def test_round_trip_through_json() -> None:
    s = TranslationSettings.model_validate(
        {"models": {"review": {"provider": "openai_compatible", "model": "test-chat-model"}}}
    )
    again = TranslationSettings.model_validate_json(s.model_dump_json())
    assert again.models.review == s.models.review
    assert again.price_table == s.price_table

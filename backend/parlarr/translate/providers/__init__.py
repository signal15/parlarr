"""LLM providers: Anthropic (official SDK) and any OpenAI-compatible chat completions API."""

from typing import Literal

from parlarr.settings.sections.translation import TranslationSettings
from parlarr.translate.base import LlmProvider
from parlarr.translate.providers.anthropic import AnthropicProvider
from parlarr.translate.providers.openai_compatible import OpenAICompatibleProvider

MIN_RESPONSE_BYTES = 4 * 1024 * 1024
RESPONSE_BYTES_PER_OUTPUT_TOKEN = 16  # generous: a token of JSON text is about 4 bytes


def build_provider(
    name: Literal["anthropic", "openai_compatible"], settings: TranslationSettings
) -> LlmProvider:
    """Raises TranslationError(code="provider_not_configured") if the provider lacks
    key/base_url. Every response body is capped (also the model list), so a misbehaving or
    hostile endpoint cannot exhaust the worker's memory."""
    timeout_s, retries = settings.request_timeout_s, settings.retries
    cap = max(MIN_RESPONSE_BYTES, RESPONSE_BYTES_PER_OUTPUT_TOKEN * settings.max_output_tokens)
    if name == "anthropic":
        return AnthropicProvider(
            settings.anthropic, timeout_s=timeout_s, retries=retries, max_response_bytes=cap
        )
    return OpenAICompatibleProvider(
        settings.openai_compatible, timeout_s=timeout_s, retries=retries, max_response_bytes=cap
    )

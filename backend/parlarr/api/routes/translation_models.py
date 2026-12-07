"""``POST /api/v1/settings/translation/models``: the model IDs a translation provider offers, for
the model pickers of Settings → Translation and the setup wizard (issue #11).

The body holds the unsaved provider connections of the ``translation`` section (``anthropic``,
``openaiCompatible``); the rest of the section is the stored one, so an unrelated unsaved field
never blocks the list. Stored secrets are merged in as Test does (``secrets.merge``), so API keys
never reach the browser. Lists are cached in memory for
``CACHE_TTL_S`` per connection (provider, base URL, key); ``refresh=true`` asks again.
"""

import hashlib
import time
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query

from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.testers import redact_check
from parlarr.core.errors import BadRequest, UpstreamError
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.settings import secrets
from parlarr.settings.sections.translation import ProviderName, TranslationSettings
from parlarr.settings.service import SettingsService, get_service
from parlarr.transcribe.base import leaves_local_network
from parlarr.translate.base import ModelInfo, TransientError, TranslationError
from parlarr.translate.providers import build_provider

router = APIRouter(prefix="/settings/translation", tags=["settings"], responses=ERROR_RESPONSES)

CACHE_TTL_S = 300.0
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ModelList(CamelModel):
    provider: ProviderName
    models: list[ModelInfo]
    # An OpenAI-compatible server on the local network: the picker shows no missing-price hint.
    # Its jobs still pause while Pause on unknown price is on, unless the price table has an
    # entry for the model (0 is fine).
    local: bool


_cache: dict[str, tuple[float, ModelList]] = {}


def _cache_key(provider: ProviderName, settings: TranslationSettings) -> str:
    config = settings.anthropic if provider == "anthropic" else settings.openai_compatible
    key = config.api_key.get_secret_value() if config.api_key else ""
    raw = f"{provider}\0{config.base_url}\0{config.allow_link_local}\0{key}"
    return hashlib.sha256(raw.encode()).hexdigest()  # the key itself is never kept here


@router.post("/models", response_model=ModelList)
async def list_translation_models(
    body: Annotated[dict[str, Any], Body()],
    service: Annotated[SettingsService, Depends(get_service)],
    provider: Annotated[ProviderName, Query()],
    refresh: Annotated[bool, Query()] = False,
) -> ModelList:
    """The provider's models, newest first where the provider sends release dates, else by ID."""
    stored = await service.get_by_name("translation")
    connections = {"anthropic", "openai_compatible"}
    incoming = stored.model_dump(mode="json", by_alias=True, exclude=connections)
    incoming |= {key: body[key] for key in ("anthropic", "openaiCompatible") if key in body}
    settings = TranslationSettings.model_validate(secrets.merge(incoming, stored))
    key = _cache_key(provider, settings)
    cached = _cache.get(key)
    if cached is not None and not refresh and time.monotonic() - cached[0] < CACHE_TTL_S:
        return cached[1]
    try:
        client = build_provider(provider, settings)
    except TranslationError as exc:
        raise BadRequest(str(exc), code=exc.code) from None
    try:
        models = await client.list_models()
    except (TranslationError, TransientError) as exc:
        message = redact_check(CheckResult(ok=False, message=str(exc)), settings).message
        raise UpstreamError(f"the model list could not be fetched: {message}") from None
    finally:
        await client.aclose()
    models.sort(key=lambda m: m.id)
    models.sort(key=lambda m: m.created_at or EPOCH, reverse=True)  # stable: undated by ID
    local = provider == "openai_compatible" and not await leaves_local_network(
        settings.openai_compatible.base_url
    )
    result = ModelList(provider=provider, models=models, local=local)
    _cache[key] = (time.monotonic(), result)
    return result

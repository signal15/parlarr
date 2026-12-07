"""Test and health registries (02-contracts.md section 10).

``SECTION_TESTERS`` dispatches ``POST /api/v1/settings/{section}/test``; ``HEALTH_SOURCES`` feeds
PR-15's health refresher. Owner PRs add one registration line each (add-only file), e.g. PR-10:
``SECTION_TESTERS["transcription"] = test_transcription``.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable

from parlarr.api import auth
from parlarr.api.deps import UNTRUSTED_PROXY_PEERS
from parlarr.api.models import HealthCheck
from parlarr.core.config import load_bootstrap
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.core.redact import MASK, redact, url_parts_pattern
from parlarr.integrations import connections
from parlarr.settings import secrets
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.sections.media_management import check_roots
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.service import get_service
from parlarr.transcribe import build_transcriber
from parlarr.translate.providers import build_provider

SECTION_TESTERS: dict[str, Callable[[CamelModel], Awaitable[CheckResult]]] = {}
HEALTH_SOURCES: dict[str, Callable[[], Awaitable[list[HealthCheck]]]] = {}


def _secret_url_parts(config: CamelModel) -> re.Pattern[str] | None:
    # A result names its service ("Webhook answered HTTP 500"), and secret URLs often hold the
    # same word as a path segment (/webhook/<token>, /sonarr behind a reverse proxy): keep it.
    labels = (kind.title for kind in connections.KINDS.values())
    return url_parts_pattern(secrets.secret_values(config), keep=labels)


def redact_check(result: CheckResult, config: CamelModel) -> CheckResult:
    """``result`` with registered secrets masked, and with every part of the secret URLs of the
    ``config`` it tested masked too, token-like or not: a server may echo its own path back (a
    webhook answering ``{"echo": "/hook/<secret word>"}``)."""
    parts = _secret_url_parts(config)

    def clean(text: str) -> str:
        text = redact(text)
        return parts.sub(MASK, text) if parts else text

    details = {k: clean(v) if isinstance(v, str) else v for k, v in result.details.items()}
    return result.model_copy(update={"message": clean(result.message), "details": details})


async def auth_health() -> list[HealthCheck]:
    """One warning per peer that sent proxy headers without being a trusted proxy, and, while
    ``disabledForLocalAddresses`` is on, one per port forwarder refused the local-address bypass
    that is still not a trusted port forwarder."""
    checks = [
        HealthCheck(
            source="auth",
            type="warning",
            message=f"proxy headers from untrusted peer {peer}; add it to trusted proxies",
        )
        for peer in sorted(UNTRUSTED_PROXY_PEERS)
    ]
    general = get_service().get_cached(GeneralSettings)
    if general.authentication_required == "disabledForLocalAddresses":
        checks += [
            HealthCheck(
                source="auth",
                type="warning",
                message=(
                    f"clients from {peer} still log in: it is a port forwarder (Docker Desktop or "
                    "the default gateway), so every client it passes on looks local; add it to "
                    "trusted port forwarders only if Parlarr's port is not reachable from outside "
                    "your network"
                ),
            )
            for peer in sorted(auth.FORWARDER_PEERS)
            if auth.forwarder_refused(peer, general)
        ]
    return checks


HEALTH_SOURCES["auth"] = auth_health


async def transcription_tester(section: CamelModel) -> CheckResult:
    """Ask the configured transcription backend whether it answers (PR-10)."""
    settings = TranscriptionSettings.model_validate(section)
    transcriber = build_transcriber(settings, models_dir=load_bootstrap().models_dir)
    if transcriber is None:
        return CheckResult(ok=False, message="Transcription is turned off or has no server URL")
    try:
        result = await transcriber.check()
        leaves = await transcriber.leaves_local_network()
    finally:
        await transcriber.aclose()
    details = {**result.details, "audioLeavesLocalNetwork": leaves}  # 02-contracts.md section 10
    return result.model_copy(update={"details": details})


async def translation_tester(section: CamelModel) -> CheckResult:
    """Ask the translation model's provider whether the model answers (PR-10)."""
    settings = TranslationSettings.model_validate(section)
    ref = settings.models.translation
    provider = build_provider(ref.provider, settings)
    try:
        return await provider.check(ref.model)
    finally:
        await provider.aclose()


SECTION_TESTERS["transcription"] = transcription_tester
SECTION_TESTERS["translation"] = translation_tester
SECTION_TESTERS["media_management"] = check_roots


HEALTH_TIMEOUT_S = 8.0  # per connection, inside the refresher's 10 s budget


async def connection_health() -> list[HealthCheck]:
    """One entry per enabled connection (``source="connection:<name>"``), checked concurrently,
    each under its own timeout so one unreachable host cannot hold up the others.

    Notification connections are left out: their check sends a real TEST notification, and this
    source runs every 5 minutes and after every save (issue #131). Only the explicit Test
    endpoints check them."""

    async def one(row: connections.ConnectionRow) -> HealthCheck:
        source = f"connection:{row.name}"
        try:
            async with asyncio.timeout(HEALTH_TIMEOUT_S):
                result = redact_check(await connections.check(row.kind, row.config), row.config)
        except TimeoutError:
            return HealthCheck(
                source=source, type="error", message=f"no response within {HEALTH_TIMEOUT_S:g} s"
            )
        except Exception as exc:
            return HealthCheck(source=source, type="error", message=redact(str(exc))[:200])
        return HealthCheck(
            source=source, type="ok" if result.ok else "error", message=result.message
        )

    rows = await connections.store.list(enabled_only=True)
    probed = [
        row
        for row in rows
        if connections.KINDS[row.kind].category is not connections.ConnectionCategory.NOTIFICATION
    ]
    return list(await asyncio.gather(*(one(row) for row in probed)))


HEALTH_SOURCES["connections"] = connection_health

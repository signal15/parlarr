"""Bazarr post-processing (02-contracts.md section 15.2, owner PR-13).

``GET /api/v1/integrations/bazarr/command`` returns the command to paste into Bazarr's custom
post-processing setting. Current Bazarr splits that command with ``shlex``, replaces a
placeholder only when it is a whole argument, drops arguments whose value is empty, strips
double quotes from both ends of every argument and runs the list without a shell. So every
placeholder is a standalone argument after a fixed single-quoted ``sh -c`` script that only uses
quoted positional parameters, which keeps spaces, quotes, ``$``, backticks and ``$(...)`` in
paths inert; ``{{provider}}``, the only value that can be empty, comes last (SEC-26).

``POST /api/v1/webhook/bazarr`` takes the request that command sends (form encoded) or the
same fields as JSON. A new subtitle in the file's learning language queues a LOW priority
(re)generation, in Hybrid mode when hybrid is enabled and transcription is configured.

Overwrite policy (01-architecture.md section 5, issue #121): the post-processing command is
something the user configured on purpose, so when Parlarr already has outputs for the video the
job is an explicit regenerate. It replaces Parlarr's own unmodified files even with
``overwrite == "never"``; a file Parlarr did not write, or one somebody edited, is never
replaced: such a request is ignored with the reason before any job is queued.
"""

import asyncio
import logging
from pathlib import Path, PurePath
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import Field, ValidationError

from parlarr.api import auth
from parlarr.api.deps import general_settings
from parlarr.api.errors import validation_details
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.errors import ParlarrError, ValidationFailed
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.paths import PathNotAllowedError
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import GeneratePayload, Priority, RequestedBy
from parlarr.library.arr_webhooks import WebhookResult
from parlarr.library.sync import media_paths
from parlarr.pipeline.language import resolve_language
from parlarr.pipeline.select import (
    cached_probe,
    effective_priority,
    generated_paths,
    output_refusal,
    transcription_configured,
)
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.sections.sources import SourceKind, SourcesSettings
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.settings.service import get_service
from parlarr.sources.models import SourceError

log = logging.getLogger(__name__)

router = APIRouter(tags=["webhooks"], responses={**ERROR_RESPONSES, 413: {}})

SCRIPT = (
    'curl -fsS -X POST "$0" --data-urlencode "video=$1" --data-urlencode "subtitle=$2" '
    '--data-urlencode "language=$3" --data-urlencode "language3=$4" '
    '--data-urlencode "provider=$5" -o /dev/null'
)
VARIABLES = [
    "{{episode}}",
    "{{subtitles}}",
    "{{subtitles_language_code2}}",
    "{{subtitles_language_code3}}",
    "{{provider}}",
]
# Characters kept as they are in the URL; everything else (quotes, backslashes, spaces) is
# percent-encoded so the URL is one shlex token inside its double quotes.
_URL_SAFE = ":/?#[]@!$&()*+,;=%~"


class BazarrPostProcess(CamelModel):
    video: str = Field(min_length=1, max_length=4096)
    subtitle: str | None = Field(None, max_length=4096)
    language: str = Field(min_length=1, max_length=32)
    language3: str | None = Field(None, max_length=32)
    provider: str | None = Field(None, max_length=128)
    series_id: str | None = Field(None, max_length=32)
    episode_id: str | None = Field(None, max_length=32)


class BazarrCommandInfo(CamelModel):
    command: str
    variables: list[str]
    instructions: str


def bazarr_command(webhook_url: str) -> str:
    url = quote(webhook_url, safe=_URL_SAFE)
    return f"sh -c '{SCRIPT}' \"{url}\" {' '.join(VARIABLES)}"


@router.get("/integrations/bazarr/command", response_model=BazarrCommandInfo)
async def get_bazarr_command(request: Request) -> BazarrCommandInfo:
    """The ready-to-paste post-processing command (with this instance's address and key)."""
    base = auth.external_origin(request, general_settings()) + request.app.state.config.url_base
    url = f"{base}/api/v1/webhook/bazarr?apikey={request.app.state.auth.api_key}"
    instructions = (
        "In Bazarr, open Settings → Subtitles → Post-Processing, turn on Custom "
        "Post-Processing and paste this command. If Bazarr reaches Parlarr at another address, "
        "replace the host in the URL. Only subtitles in a language you learn queue generation; "
        "forced subtitles are ignored."
    )
    return BazarrCommandInfo(
        command=bazarr_command(url), variables=VARIABLES, instructions=instructions
    )


_SCHEMA = BazarrPostProcess.model_json_schema(by_alias=True)


@router.post(
    "/webhook/bazarr",
    response_model=WebhookResult,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/x-www-form-urlencoded": {"schema": _SCHEMA},
                "application/json": {"schema": _SCHEMA},
            },
        }
    },
)
async def bazarr_webhook(request: Request) -> WebhookResult:
    """A subtitle Bazarr downloaded: queue (re)generation if it is in the learning language."""
    return await handle(await _body(request))


async def _body(request: Request) -> BazarrPostProcess:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    data: Any
    try:
        if content_type in ("application/x-www-form-urlencoded", "multipart/form-data"):
            data = dict(await request.form())
        else:
            data = await request.json()
    except ValueError:
        raise ValidationFailed("The body is neither form data nor JSON") from None
    try:
        return BazarrPostProcess.model_validate(data)
    except ValidationError as exc:
        details = validation_details(exc.errors(), ("body",))
        raise ValidationFailed("The request is not valid", details=details) from None


def _ignored(message: str) -> WebhookResult:
    return WebhookResult(
        accepted=False, event_type="PostProcess", action="ignored", job_ids=[], message=message
    )


async def handle(body: BazarrPostProcess) -> WebhookResult:
    paths = await media_paths()
    try:
        video = Path(await asyncio.to_thread(paths.local, body.video))
    except PathNotAllowedError:
        log.warning(
            "Bazarr post-processing: %s is outside the library roots", PurePath(body.video).name
        )
        raise ValidationFailed(
            "The video path is outside the library roots", code="path_not_allowed"
        ) from None
    code, _, modifier = body.language.partition(":")
    language = get_language(code.strip())
    if language is None:
        return _ignored("unknown subtitle language")
    subtitle = PurePath(body.subtitle).name.casefold() if body.subtitle else ""
    if "forced" in modifier.casefold() or ".forced." in subtitle:  # lesson 1: forced = partial
        return _ignored("forced subtitles are not used")
    service = get_service()
    languages = service.get_cached(LanguagesSettings)
    if language.code not in [item.code for item in languages.learning_languages]:
        return _ignored(f"{language.name} is not a learning language")
    try:
        probe = await cached_probe(video)
        async with session_scope() as session:
            effective = await resolve_language(
                GeneratePayload(video_path=str(video)), probe, languages, session
            )
            priority = await effective_priority(
                str(video), session, service.get_cached(SourcesSettings).priority
            )
    except (SourceError, ParlarrError) as exc:
        return _ignored(f"{video.name}: {exc}")
    if effective.code != language.code:
        return _ignored(f"{video.name} is learnt in {effective.name}, not {language.name}")
    hybrid = any(i.kind is SourceKind.HYBRID and i.enabled for i in priority) and (
        transcription_configured(service.get_cached(TranscriptionSettings))
    )
    payload = GeneratePayload(
        video_path=str(video),
        language=language.code,
        source=SourceKind.HYBRID if hybrid else None,
        regenerate=bool(await generated_paths(str(video))),
    )
    if (refusal := await output_refusal(payload)) is not None:
        return _ignored(refusal)
    ref = await queue.enqueue_generate(
        payload,
        title=f"{video.stem} ({language.code})",
        requested_by=RequestedBy.WEBHOOK,
        priority=Priority.LOW,
    )
    if ref is None:
        return _ignored(f"{video.name} is blocklisted")
    return WebhookResult(
        accepted=True,
        event_type="PostProcess",
        action="queued",
        job_ids=[ref.id],
        message=f"{video.name}: generation queued"
        if ref.created
        else f"{video.name}: already queued",
    )

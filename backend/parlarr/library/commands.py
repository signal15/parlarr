"""The command API (``POST /api/v1/command``, 02-contracts.md section 13.2): a discriminated
union on ``name``. ``path`` values are remote paths (as Sonarr, Radarr or Bazarr see them),
mapped with ``media_management.path_mappings`` unless already local, and must resolve inside the
library roots (403 ``path_not_allowed``, 01-architecture.md section 8).

The models live here, next to the code that runs them, like ``WebhookResult`` in
``arr_webhooks``.
"""

import asyncio
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator

from parlarr.core.errors import ValidationFailed
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.integrations.connections import store
from parlarr.jobs import queue, scheduler
from parlarr.jobs.payloads import (
    GeneratePayload,
    JobType,
    LibrarySyncPayload,
    Priority,
    ProbePayload,
    RequestedBy,
)
from parlarr.library.sync import ARR_KINDS, media_paths
from parlarr.settings.sections.output_style import LayoutMode

type PathStr = Annotated[str, Field(min_length=1, max_length=4096)]


def _language(value: str | None) -> str | None:
    if value is None:
        return None
    language = get_language(value)
    if language is None:
        raise ValueError(f"unknown language {value!r}")
    return language.code


class GenerateCommand(CamelModel):
    name: Literal["Generate"]
    path: PathStr
    language: str | None = Field(None, max_length=16)
    layout: LayoutMode | None = None
    regenerate: bool = False

    _check_language = field_validator("language")(_language)


class RegenerateCommand(CamelModel):
    name: Literal["Regenerate"]
    path: PathStr
    language: str | None = Field(None, max_length=16)

    _check_language = field_validator("language")(_language)


class ProbeCommand(CamelModel):
    name: Literal["Probe"]
    path: PathStr


class LibrarySyncCommand(CamelModel):
    name: Literal["LibrarySync"]
    connection_id: int | None = None
    full: bool = False


class RunTaskCommand(CamelModel):
    name: Literal["RunTask"]
    task: str = Field(min_length=1, max_length=64)


class CancelJobCommand(CamelModel):
    name: Literal["CancelJob"]
    job_id: int


type CommandRequest = Annotated[
    GenerateCommand
    | RegenerateCommand
    | ProbeCommand
    | LibrarySyncCommand
    | RunTaskCommand
    | CancelJobCommand,
    Field(discriminator="name"),
]


class CommandResponse(CamelModel):
    name: str
    job_ids: list[int]
    message: str


async def local_path(remote: str) -> Path:
    """Mapped, resolved inside the library roots (``PathNotAllowedError`` → 403) and existing."""
    paths = await media_paths()
    local = Path(await asyncio.to_thread(paths.local, remote))
    if not await asyncio.to_thread(local.is_file):
        raise ValidationFailed(f"{local.name} does not exist", code="file_missing")
    return local


def _response(name: str, ref: queue.JobRef | None, created: str) -> CommandResponse:
    if ref is None:
        return CommandResponse(name=name, job_ids=[], message="the file is blocklisted")
    message = created if ref.created else f"job {ref.id} is already {ref.status}"
    return CommandResponse(name=name, job_ids=[ref.id], message=message)


async def _generate(
    name: str, path: str, language: str | None, layout: LayoutMode | None, regenerate: bool
) -> CommandResponse:
    video = await local_path(path)
    payload = GeneratePayload(
        video_path=str(video), language=language, layout=layout, regenerate=regenerate
    )
    ref = await queue.enqueue_generate(
        payload,
        title=video.stem + (f" ({language})" if language else ""),
        requested_by=RequestedBy.API,
        priority=Priority.HIGH,
        respect_blocklist=False,
    )
    return _response(name, ref, "generation queued")


async def _library_sync(command: LibrarySyncCommand) -> CommandResponse:
    title = "Full library sync" if command.full else "Library sync"
    if command.connection_id is not None:
        row = await store.get(command.connection_id)
        if row.kind not in ARR_KINDS:
            raise ValidationFailed(f"connection {row.id} is not a Sonarr or Radarr connection")
        if not row.enabled:
            raise ValidationFailed(f"connection {row.name!r} is disabled")
        title += f": {row.name}"
    ref = await queue.enqueue(
        JobType.LIBRARY_SYNC,
        LibrarySyncPayload(connection_id=command.connection_id, full=command.full),
        title=title,
        requested_by=RequestedBy.API,
        priority=Priority.HIGH,
    )
    return _response(command.name, ref, "library sync queued")


async def run(command: CommandRequest) -> CommandResponse:
    match command:
        case GenerateCommand():
            return await _generate(
                command.name, command.path, command.language, command.layout, command.regenerate
            )
        case RegenerateCommand():
            return await _generate(command.name, command.path, command.language, None, True)
        case ProbeCommand():
            video = await local_path(command.path)
            ref = await queue.enqueue(
                JobType.PROBE,
                ProbePayload(video_path=str(video)),
                title=f"Probe {video.name}",
                requested_by=RequestedBy.API,
                priority=Priority.HIGH,
                video_path=str(video),
            )
            return _response(command.name, ref, "probe queued")
        case LibrarySyncCommand():
            return await _library_sync(command)
        case RunTaskCommand():
            ref = await scheduler.run_task_now(command.task)
            return _response(command.name, ref, f"task {command.task} queued")
        case CancelJobCommand():
            job = await queue.cancel(command.job_id)
            return CommandResponse(
                name=command.name, job_ids=[job.id], message=f"job {job.id} is {job.status}"
            )

"""``POST /api/v1/generate``: queue generate jobs for video files inside the library roots
(02-contracts.md section 13, owner PR-10)."""

import asyncio
from pathlib import Path
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import Field, field_validator

from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.languages import get_language
from parlarr.core.models import CamelModel
from parlarr.core.paths import resolve_within
from parlarr.db.models.library import MediaFile
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import GeneratePayload, Priority, RequestedBy
from parlarr.jobs.queue import JobRef
from parlarr.pipeline.select import output_refusal
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.settings.sections.output_style import LayoutMode
from parlarr.settings.sections.sources import SourceKind
from parlarr.settings.service import get_service
from parlarr.sources.models import TrackRef

router = APIRouter(tags=["generate"], responses=ERROR_RESPONSES)


def library_roots() -> list[str]:
    return get_service().get_cached(MediaManagementSettings).library_roots


def confine(path: str) -> Path:
    """The real path of an API-supplied path inside a library root (403 ``path_not_allowed``)."""
    return resolve_within(path, library_roots())


PathStr = Annotated[str, Field(min_length=1, max_length=4096)]


class GenerateRequest(CamelModel):
    video_paths: list[PathStr] = Field(min_length=1, max_length=500)
    language: str | None = None
    layout: LayoutMode | None = None
    source: SourceKind | None = None
    track: TrackRef | None = None
    regenerate: bool = False
    priority: int | None = Field(None, ge=-100, le=100)

    @field_validator("language")
    @classmethod
    def _language(cls, value: str | None) -> str | None:
        if value is None:
            return None
        language = get_language(value)
        if language is None:
            raise ValueError(f"unknown language {value!r}")
        return language.code


class SkippedItem(CamelModel):
    video_path: str
    reason: str


class GenerateResponse(CamelModel):
    jobs: list[JobRef]
    skipped: list[SkippedItem]


@router.post("/generate", response_model=GenerateResponse)
async def generate(body: GenerateRequest) -> GenerateResponse:
    """Queue one generate job per file (an active job for the same file and language is
    returned instead). Manual requests run even for blocklisted files; the job says so. A library
    file's job carries its title (``titleKind``/``titleId``, as Regenerate does), so per-title
    history and cost attribution see "Change source" jobs too."""
    # A cycle otherwise: mediafiles imports routes that import ``confine`` from here.
    from parlarr.api.routes.mediafiles import title_of

    paths = [confine(path) for path in body.video_paths]
    priority = body.priority
    if priority is None:
        priority = Priority.HIGH if len(paths) == 1 else Priority.NORMAL
    jobs: list[JobRef] = []
    skipped: list[SkippedItem] = []
    for raw, path in zip(body.video_paths, paths, strict=True):
        if not await asyncio.to_thread(path.is_file):
            skipped.append(SkippedItem(video_path=str(path), reason="the file does not exist"))
            continue
        async with session_scope() as session:
            # The stored path as sent (title detail sends it), or its real path.
            query = sa.select(MediaFile).where(MediaFile.path.in_([raw, str(path)])).limit(1)
            file = await session.scalar(query)
            owner = await title_of(session, file) if file is not None else None
        payload = GeneratePayload(
            video_path=str(path),
            language=body.language,
            layout=body.layout,
            source=body.source,
            track=body.track,
            regenerate=body.regenerate,
            title_kind=owner[0] if owner else None,
            title_id=owner[1] if owner else None,
        )
        title = (owner[2] if owner else path.stem) + (
            f" ({body.language})" if body.language else ""
        )
        if (refusal := await output_refusal(payload)) is not None:
            skipped.append(SkippedItem(video_path=str(path), reason=refusal))
            continue
        ref = await queue.enqueue_generate(
            payload,
            title=title,
            requested_by=RequestedBy.API,
            priority=priority,
            respect_blocklist=False,
        )
        if ref is not None:
            jobs.append(ref)
    return GenerateResponse(jobs=jobs, skipped=skipped)

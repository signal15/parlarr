"""``POST /api/v1/cuesets/{id}/render``: re-render a stored cue set (02-contracts.md section
13.1, owner PR-16; build plan P3). Title detail "Change layout" and the cue editor use it."""

import asyncio

import sqlalchemy as sa
from fastapi import APIRouter

from parlarr.api.models import ERROR_RESPONSES, PathId
from parlarr.api.routes.generate import confine
from parlarr.api.routes.mediafiles import title_of
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.models.library import MediaFile
from parlarr.db.models.pipeline import CueSet
from parlarr.db.session import session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import GeneratePayload, JobType, Priority, RequestedBy
from parlarr.jobs.queue import JobRef
from parlarr.settings.sections.output_style import LayoutMode

router = APIRouter(tags=["render"], responses=ERROR_RESPONSES)


class RenderRequest(CamelModel):
    layout: LayoutMode | None = None  # None = the title's layout override, else output_style


@router.post("/cuesets/{id:int}/render", response_model=JobRef)
async def render_cue_set(id: PathId, body: RenderRequest) -> JobRef:
    """Queue a re-render job: a ``generate`` job with ``fromCueSetId`` that runs only the
    ``render`` and ``write`` stages from the stored cues (no transcription, no LLM request) and
    may replace Parlarr's own unmodified outputs (01-architecture.md sections 4.3 and 5). An
    active job for the same file and language is returned instead (``created: false``)."""
    async with session_scope() as session:
        cue_set = await session.get(CueSet, id)
        if cue_set is None:
            raise NotFound(f"cue set {id} does not exist")
        file = await session.scalar(
            sa.select(MediaFile).where(MediaFile.path == cue_set.video_path)
        )
        title = await title_of(session, file) if file is not None else None
    path = confine(cue_set.video_path)
    if not await asyncio.to_thread(path.is_file):
        raise NotFound("the video file of this cue set no longer exists")
    payload = GeneratePayload(
        video_path=str(path),
        language=cue_set.language,
        layout=body.layout,
        from_cue_set_id=id,
        title_kind=title[0] if title else None,
        title_id=title[1] if title else None,
    )
    name = title[2] if title else path.stem
    # A manual request: runs even for a blocklisted file (as POST /generate does).
    return await queue.enqueue(
        JobType.GENERATE,
        payload,
        title=f"{name} · re-render ({cue_set.language})",
        requested_by=RequestedBy.UI,
        priority=Priority.HIGH,
        video_path=payload.video_path,
        language=payload.language,
    )

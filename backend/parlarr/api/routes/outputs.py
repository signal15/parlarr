"""Generated files: list with status, download, delete (only files whose bytes still match the
registry; 01-architecture.md section 5)."""

import asyncio
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import Field

from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.routes.generate import PathStr, confine
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.models.pipeline import CueSet, GeneratedFile
from parlarr.db.session import session_scope
from parlarr.pipeline.outputs import current_style_hashes, delete_output, file_status

router = APIRouter(tags=["outputs"], responses=ERROR_RESPONSES)


class GeneratedFileResource(CamelModel):
    id: int
    path: str
    video_path: str
    language: str
    kind: str
    layout: str | None
    size: int
    sha256: str
    status: Literal["ok", "missing", "modified", "out_of_date"]
    job_id: int | None
    cue_set_id: int | None
    created_at: datetime
    updated_at: datetime


class OutputsDeleteRequest(CamelModel):
    ids: list[int] = Field(default_factory=list, max_length=500)
    video_paths: list[PathStr] = Field(default_factory=list, max_length=500)


class OutputsDeleteResult(CamelModel):
    deleted: list[str]
    kept_modified: list[str]


def _resource(
    row: GeneratedFile,
    edited_at: datetime | None,
    rendered_at: datetime | None,
    style_hashes: Mapping[str, str] | None = None,
) -> GeneratedFileResource:
    return GeneratedFileResource(
        id=row.id,
        path=row.path,
        video_path=row.video_path,
        language=row.language,
        kind=row.kind,
        layout=row.layout,
        size=row.size,
        sha256=row.sha256,
        status=file_status(
            row, edited_at=edited_at, rendered_at=rendered_at, style_hashes=style_hashes
        ),
        job_id=row.job_id,
        cue_set_id=row.cue_set_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/outputs", response_model=list[GeneratedFileResource])
async def list_outputs(
    video_path: Annotated[list[PathStr] | None, Query(alias="videoPath", max_length=500)] = None,
) -> list[GeneratedFileResource]:
    """Every registered output, or those of the given videos."""
    query = (
        sa.select(GeneratedFile, CueSet.edited_at, CueSet.rendered_at)
        .outerjoin(CueSet, CueSet.id == GeneratedFile.cue_set_id)
        .order_by(GeneratedFile.video_path, GeneratedFile.path)
    )
    if video_path:
        query = query.where(GeneratedFile.video_path.in_([str(confine(p)) for p in video_path]))
    async with session_scope() as session:
        rows = (await session.execute(query)).all()
    style = await asyncio.to_thread(current_style_hashes)
    return [await asyncio.to_thread(_resource, *row, style) for row in rows]


async def _row(id: int) -> GeneratedFile:
    async with session_scope() as session:
        row = await session.get(GeneratedFile, id)
    if row is None:
        raise NotFound(f"output {id} does not exist")
    return row


@router.get("/outputs/{id:int}/content", response_class=FileResponse)
async def get_output_content(id: int) -> FileResponse:
    path = Path((await _row(id)).path)
    if not await asyncio.to_thread(path.is_file):
        raise NotFound(f"{path.name} no longer exists")
    return FileResponse(path, filename=path.name, media_type="text/plain; charset=utf-8")


@router.delete("/outputs/{id:int}", response_model=OutputsDeleteResult)
async def remove_output(id: int) -> OutputsDeleteResult:
    """Delete the file if it is unchanged; an edited file is kept and only forgotten. The answer
    says which happened, in the shape of ``POST /outputs/delete``."""
    path = (await _row(id)).path
    async with session_scope() as session:
        deleted = await delete_output(id, session)
    return OutputsDeleteResult(
        deleted=[path] if deleted else [], kept_modified=[] if deleted else [path]
    )


@router.post("/outputs/delete", response_model=OutputsDeleteResult)
async def delete_outputs(body: OutputsDeleteRequest) -> OutputsDeleteResult:
    """Delete the given outputs and those of the given videos. An unknown id fails the whole
    request (404 listing the ids) before anything is deleted."""
    videos = [str(confine(p)) for p in body.video_paths]
    async with session_scope() as session:
        found = (
            await session.execute(
                sa.select(GeneratedFile.id, GeneratedFile.path).where(
                    sa.or_(GeneratedFile.id.in_(body.ids), GeneratedFile.video_path.in_(videos))
                )
            )
        ).all()
        targets: dict[int, str] = dict(found)
    unknown = sorted(set(body.ids) - set(targets))
    if unknown:
        raise NotFound(f"outputs do not exist: {', '.join(map(str, unknown))}")
    deleted: list[str] = []
    kept: list[str] = []
    for row_id, path in targets.items():
        async with session_scope() as session:
            (deleted if await delete_output(row_id, session) else kept).append(path)
    return OutputsDeleteResult(deleted=deleted, kept_modified=kept)

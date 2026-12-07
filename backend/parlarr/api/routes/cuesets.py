"""Cue sets and their cues (read-only here; the cue editor's PUT is PR-19)."""

from datetime import datetime
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Query

from parlarr.api.models import ERROR_RESPONSES, Page
from parlarr.api.routes.generate import confine
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel, Cue
from parlarr.db.models.pipeline import CueRow, CueSet
from parlarr.db.session import session_scope
from parlarr.pipeline.models import REVIEW_FLAGS

router = APIRouter(tags=["cuesets"], responses=ERROR_RESPONSES)


class CueSetResource(CamelModel):
    id: int
    video_path: str
    language: str
    job_id: int | None
    source_kind: str
    source_detail: dict[str, Any]
    cue_count: int
    flagged_count: int
    edited_count: int
    is_current: bool
    created_at: datetime
    edited_at: datetime | None
    rendered_at: datetime | None


class CueResource(Cue):
    cue_set_id: int
    edited: bool


def _flagged(data: dict[str, Any]) -> bool:
    return bool(REVIEW_FLAGS.intersection(data.get("flags") or ()))


async def _resources(sets: list[CueSet]) -> list[CueSetResource]:
    async with session_scope() as session:
        rows = await session.execute(
            sa.select(CueRow.cue_set_id, CueRow.data, CueRow.edited).where(
                CueRow.cue_set_id.in_([s.id for s in sets])
            )
        )
        flagged: dict[int, int] = {}
        edited: dict[int, int] = {}
        for cue_set_id, data, was_edited in rows:
            flagged[cue_set_id] = flagged.get(cue_set_id, 0) + _flagged(data)
            edited[cue_set_id] = edited.get(cue_set_id, 0) + was_edited
    return [
        CueSetResource(
            id=s.id,
            video_path=s.video_path,
            language=s.language,
            job_id=s.job_id,
            source_kind=s.source_kind,
            source_detail=s.source_detail,
            cue_count=s.cue_count,
            flagged_count=flagged.get(s.id, 0),
            edited_count=edited.get(s.id, 0),
            is_current=s.is_current,
            created_at=s.created_at,
            edited_at=s.edited_at,
            rendered_at=s.rendered_at,
        )
        for s in sets
    ]


@router.get("/cuesets", response_model=list[CueSetResource])
async def list_cue_sets(
    video_path: Annotated[str | None, Query(alias="videoPath")] = None,
    language: str | None = None,
) -> list[CueSetResource]:
    query = sa.select(CueSet).order_by(CueSet.id.desc())
    if video_path is not None:
        query = query.where(CueSet.video_path == str(confine(video_path)))
    if language is not None:
        query = query.where(CueSet.language == language)
    async with session_scope() as session:
        sets = list(await session.scalars(query))
    return await _resources(sets)


async def _cue_set(id: int) -> CueSet:
    async with session_scope() as session:
        cue_set = await session.get(CueSet, id)
    if cue_set is None:
        raise NotFound(f"cue set {id} does not exist")
    return cue_set


@router.get("/cuesets/{id:int}", response_model=CueSetResource)
async def get_cue_set(id: int) -> CueSetResource:
    return (await _resources([await _cue_set(id)]))[0]


@router.get("/cuesets/{id:int}/cues", response_model=Page[CueResource])
async def list_cues(
    id: int,
    filter: Literal["all", "review"] = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=500)] = 50,
) -> Page[CueResource]:
    """Cues in index order; ``filter=review`` keeps cues flagged for review (low confidence,
    contamination suspect, transliteration mismatch, fixed source, missing gloss)."""
    await _cue_set(id)
    async with session_scope() as session:
        rows = list(
            await session.scalars(
                sa.select(CueRow).where(CueRow.cue_set_id == id).order_by(CueRow.idx)
            )
        )
    if filter == "review":
        rows = [row for row in rows if _flagged(row.data)]
    chunk = rows[(page - 1) * page_size : page * page_size]
    return Page(
        page=page,
        page_size=page_size,
        total_records=len(rows),
        records=[
            CueResource.model_validate({**row.data, "cue_set_id": id, "edited": row.edited})
            for row in chunk
        ],
    )

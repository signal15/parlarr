"""``PUT /api/v1/cuesets/{id}/cues/{index}``: the cue review editor saves one cue (02-contracts.md
section 13.1, owner PR-19). Re-rendering afterwards is ``POST /cuesets/{id}/render``."""

from typing import Annotated

from fastapi import APIRouter, Path

from parlarr.api.models import ERROR_RESPONSES, MAX_DB_ID, PathId
from parlarr.api.routes.cuesets import CueResource
from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import update_cue
from parlarr.pipeline.models import CueUpdate

router = APIRouter(tags=["cuesets"], responses=ERROR_RESPONSES)


@router.put("/cuesets/{id:int}/cues/{index:int}", response_model=CueResource)
async def put_cue(
    id: PathId, index: Annotated[int, Path(ge=0, le=MAX_DB_ID)], body: CueUpdate
) -> CueResource:
    """Merge ``body`` into the stored cue and re-validate it (every gloss must point at a token,
    ``translit`` must match the tokens, the end must follow the start; 422 details name the
    field). The cue becomes ``edited`` and loses ``low_confidence``, ``contamination_suspect``
    and ``needs_gloss``; the set's outputs are out of date until it is re-rendered."""
    async with session_scope() as session:
        cue = await update_cue(id, index, body, session)
    return CueResource.model_validate({**cue.model_dump(), "cue_set_id": id, "edited": True})

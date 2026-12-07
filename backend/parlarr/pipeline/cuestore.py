"""Cue sets in the database: the verified cues of each generation, re-rendered and edited later
(02-contracts.md section 6.7)."""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from pydantic.alias_generators import to_camel
from sqlalchemy.ext.asyncio import AsyncSession

from parlarr.core import events
from parlarr.core.errors import NotFound, ValidationFailed
from parlarr.core.models import Cue, CueFlag
from parlarr.db.models.pipeline import CueRow, CueSet
from parlarr.jobs import payloads
from parlarr.pipeline.models import MAX_WORD_CHARS, CueUpdate, SourcePlan
from parlarr.pipeline.outputs import publish_after_commit

# A reviewed cue is no longer low-confidence, suspect or waiting for a gloss; source_fixed and the
# rest stay.
_CLEARED_BY_EDIT = frozenset(
    {CueFlag.LOW_CONFIDENCE, CueFlag.CONTAMINATION_SUSPECT, CueFlag.NEEDS_GLOSS}
)
_REQUIRED = ("source", "tokens", "lit", "natural", "start_ms", "end_ms")


async def save_cue_set(
    video_path: str,
    language: str,
    job_id: int | None,
    plan: SourcePlan,
    cues: Sequence[Cue],
    session: AsyncSession,
) -> int:
    """Store the cues as the new current set of ``(video_path, language)``. The old current
    flag is cleared first, in the same transaction (one current set, enforced by a partial
    unique index). Sets an earlier, interrupted run of the same job saved are replaced."""
    if job_id is not None:
        await session.execute(
            sa.delete(CueSet).where(CueSet.job_id == job_id, CueSet.rendered_at.is_(None))
        )
    await session.execute(
        sa.update(CueSet)
        .where(CueSet.video_path == video_path, CueSet.language == language, CueSet.is_current)
        .values(is_current=False)
    )
    await session.flush()
    cue_set = CueSet(
        video_path=video_path,
        language=language,
        job_id=job_id,
        source_kind=plan.primary.kind,
        source_detail=plan.model_dump(
            mode="json", include={"primary", "reference", "native_reference"}
        ),
        cue_count=len(cues),
        is_current=True,
        created_at=payloads.now(),
    )
    session.add(cue_set)
    await session.flush()
    session.add_all(
        CueRow(
            cue_set_id=cue_set.id,
            idx=cue.index,
            start_ms=cue.start_ms,
            end_ms=cue.end_ms,
            data=cue.model_dump(mode="json", by_alias=False),
        )
        for cue in cues
    )
    return cue_set.id


async def load_cues(cue_set_id: int, session: AsyncSession) -> list[Cue]:
    if await session.get(CueSet, cue_set_id) is None:
        raise NotFound(f"cue set {cue_set_id} does not exist")
    rows = await session.scalars(
        sa.select(CueRow).where(CueRow.cue_set_id == cue_set_id).order_by(CueRow.idx)
    )
    return [Cue.model_validate(row.data) for row in rows]


def _alignment_errors(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The brief section 2 cross-field rules as field-level 422 details (``loc`` in the camelCase
    request shape) so the editor can show each message next to its input (lesson 6)."""
    nulls = [name for name in _REQUIRED if data.get(name) is None]
    if nulls:  # only translit may be sent as null
        return [
            {"loc": ["body", to_camel(name)], "msg": "may not be null", "type": "null"}
            for name in nulls
        ]
    tokens: list[str] = data["tokens"]
    details: list[dict[str, Any]] = []
    for i, (gloss, token) in enumerate(data["lit"]):
        if len(gloss) > MAX_WORD_CHARS:  # LitPair is shared with the LLM output, so bound it here
            msg = f"gloss is longer than {MAX_WORD_CHARS} characters"
            details.append({"loc": ["body", "lit", i, "gloss"], "msg": msg, "type": "too_long"})
        if token >= len(tokens):
            shown = gloss if len(gloss) <= 40 else gloss[:40] + "..."
            msg = f"gloss {shown!r} points at token {token}, but the cue has {len(tokens)} tokens"
            details.append({"loc": ["body", "lit", i, "token"], "msg": msg, "type": "token_index"})
    translit = data.get("translit")
    if translit is not None and len(translit) != len(tokens):
        msg = f"translit has {len(translit)} items but there are {len(tokens)} tokens"
        details.append({"loc": ["body", "translit"], "msg": msg, "type": "translit_length"})
    if data["end_ms"] <= data["start_ms"]:
        msg = f"the end ({data['end_ms']} ms) must be after the start ({data['start_ms']} ms)"
        details.append({"loc": ["body", "endMs"], "msg": msg, "type": "timing"})
    return details


async def update_cue(cue_set_id: int, index: int, update: CueUpdate, session: AsyncSession) -> Cue:
    """Merge the editor's changes into the stored cue, re-validate it, mark it edited and clear
    ``low_confidence``, ``contamination_suspect`` and ``needs_gloss``. ``cue_sets.edited_at``
    moves forward, so the set's outputs are out of date until the next render;
    ``cueset.updated`` follows the commit.
    Raises ``NotFound`` for an unknown set or index and ``ValidationFailed`` (field-level details)
    when the merged cue breaks the alignment rules."""
    cue_set = await session.get(CueSet, cue_set_id)
    if cue_set is None:
        raise NotFound(f"cue set {cue_set_id} does not exist")
    row = await session.get(CueRow, (cue_set_id, index))
    if row is None:
        raise NotFound(f"cue set {cue_set_id} has no cue {index}")
    data = row.data | update.model_dump(mode="json", by_alias=False, exclude_unset=True)
    if details := _alignment_errors(data):
        raise ValidationFailed(details[0]["msg"], details=details)
    cue = Cue.model_validate(data)
    cue.flags = [flag for flag in cue.flags if flag not in _CLEARED_BY_EDIT]
    row.data = cue.model_dump(mode="json", by_alias=False)
    row.start_ms, row.end_ms, row.edited = cue.start_ms, cue.end_ms, True
    cue_set.edited_at = payloads.now()
    publish_after_commit(
        session,
        events.EventType.CUESET_UPDATED,
        events.CueSetUpdated(
            cue_set_id=cue_set_id,
            video_path=cue_set.video_path,
            language=cue_set.language,
            edited_indexes=[index],
        ),
    )
    return cue

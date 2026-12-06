"""``pipeline.cuestore.update_cue`` (PR-19): merge, re-validate, mark edited, clear review flags,
move ``edited_at`` and publish ``cueset.updated`` after the commit (lesson 6)."""

from typing import Any

import pytest

from parlarr.core import events
from parlarr.core.errors import NotFound, ValidationFailed
from parlarr.core.models import CueFlag, LitPair
from parlarr.db.models.pipeline import CueRow, CueSet
from parlarr.db.session import session_scope
from parlarr.pipeline.cuestore import load_cues, save_cue_set, update_cue
from parlarr.pipeline.models import CueUpdate
from tests.pipeline.test_cuestore import PLAN, cue
from tests.plugins.jobs import EventLog

pytestmark = pytest.mark.anyio

FLAGS = [CueFlag.LOW_CONFIDENCE.value, CueFlag.SOURCE_FIXED.value, CueFlag.CONTAMINATION_SUSPECT]


async def stored_set() -> int:
    flagged = cue(1, flags=FLAGS, original_text="Bonjur Inès", whisper_text="Bonjour Agnès")
    async with session_scope() as session:
        return await save_cue_set("/media/v.mkv", "fr", None, PLAN, [cue(0), flagged], session)


async def edit(cue_set_id: int, index: int, **fields: Any) -> None:
    async with session_scope() as session:
        await update_cue(cue_set_id, index, CueUpdate.model_validate(fields), session)


async def test_update_merges_marks_edited_and_clears_review_flags(
    job_db: None, event_log: type[EventLog]
) -> None:
    log = event_log(events.EventType.CUESET_UPDATED)
    cue_set_id = await stored_set()
    await edit(cue_set_id, 1, natural="Hello, Inès!", endMs=1950)
    async with session_scope() as session:
        cues = await load_cues(cue_set_id, session)
        row = await session.get(CueRow, (cue_set_id, 1))
        untouched = await session.get(CueRow, (cue_set_id, 0))
        cue_set = await session.get(CueSet, cue_set_id)
    assert row is not None and untouched is not None and cue_set is not None
    edited = cues[1]
    assert (edited.natural, edited.end_ms, edited.source) == ("Hello, Inès!", 1950, "Bonjour Inès")
    assert edited.flags == [CueFlag.SOURCE_FIXED.value]  # still a fixed source; reviewed now
    assert (edited.original_text, edited.whisper_text) == ("Bonjur Inès", "Bonjour Agnès")
    assert (row.edited, row.end_ms, untouched.edited) == (True, 1950, False)
    assert cue_set.edited_at is not None
    await log.wait(events.EventType.CUESET_UPDATED)
    assert log.of(events.EventType.CUESET_UPDATED) == [
        {
            "cueSetId": cue_set_id,
            "videoPath": "/media/v.mkv",
            "language": "fr",
            "editedIndexes": [1],
        }
    ]


async def test_update_replaces_tokens_glosses_and_removes_translit(job_db: None) -> None:
    cue_set_id = await stored_set()
    await edit(cue_set_id, 0, translit=["bon-zhoor", "ee-nes"])
    await edit(
        cue_set_id,
        0,
        source="Bonjour, Inès",
        tokens=["Bonjour", ",", "Inès"],
        lit=[["hello", 0], {"gloss": "Inès", "token": 2}],
        translit=None,
    )
    async with session_scope() as session:
        (updated, _) = await load_cues(cue_set_id, session)
    assert updated.tokens == ["Bonjour", ",", "Inès"]
    assert updated.lit == [LitPair(gloss="hello", token=0), LitPair(gloss="Inès", token=2)]
    assert updated.translit is None


async def test_lesson6_cue_update_rejects_bad_token_index(job_db: None) -> None:
    """Every gloss points at a source token: an edit that leaves a gloss pointing past the tokens
    is refused with the field that is wrong, and nothing is stored."""
    cue_set_id = await stored_set()
    with pytest.raises(ValidationFailed) as refused:
        await edit(cue_set_id, 1, lit=[["hello", 0], ["Inès", 2]])
    assert refused.value.details == [
        {
            "loc": ["body", "lit", 1, "token"],
            "msg": "gloss 'Inès' points at token 2, but the cue has 2 tokens",
            "type": "token_index",
        }
    ]
    # Shrinking the tokens orphans the stored gloss of token 1 the same way.
    with pytest.raises(ValidationFailed) as shrunk:
        await edit(cue_set_id, 1, tokens=["Bonjour"])
    assert [d["loc"] for d in shrunk.value.details] == [["body", "lit", 1, "token"]]
    async with session_scope() as session:
        row = await session.get(CueRow, (cue_set_id, 1))
        cue_set = await session.get(CueSet, cue_set_id)
    assert row is not None and cue_set is not None
    assert (row.edited, cue_set.edited_at, row.data["flags"]) == (False, None, FLAGS)


@pytest.mark.parametrize(
    ("fields", "loc", "type_"),
    [
        ({"translit": ["one"]}, ["body", "translit"], "translit_length"),
        ({"startMs": 2000}, ["body", "endMs"], "timing"),
        ({"natural": None}, ["body", "natural"], "null"),
        ({"tokens": None}, ["body", "tokens"], "null"),
    ],
)
async def test_update_rejects_broken_cues_field_by_field(
    job_db: None, fields: dict[str, Any], loc: list[object], type_: str
) -> None:
    cue_set_id = await stored_set()
    with pytest.raises(ValidationFailed) as refused:
        await edit(cue_set_id, 1, **fields)
    assert [(d["loc"], d["type"]) for d in refused.value.details] == [(loc, type_)]


async def test_update_of_a_missing_set_or_cue_is_not_found(job_db: None) -> None:
    cue_set_id = await stored_set()
    with pytest.raises(NotFound, match="does not exist"):
        await edit(cue_set_id + 1, 0, natural="x")
    with pytest.raises(NotFound, match="has no cue 7"):
        await edit(cue_set_id, 7, natural="x")
